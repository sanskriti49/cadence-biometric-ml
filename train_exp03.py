"""train_exp03.py - EXPERIMENT 3: better negatives + padding-aware encoder.

Idea in one line: the baseline picks triplets at random, so most of them
are too easy and teach the model nothing. Here we pick triplets the model
currently finds confusing, with extra focus on targeted impostors
(someone else typing the victim's own credentials).

  * Encoder (model_v2): ignores zero-padding when averaging over time,
    uses LayerNorm instead of BatchNorm in the fusion layer, and learns
    a small gate that balances the keyboard and mouse branches.
    Input windows are longer: 96 key rows, 256 mouse rows.
  * Smarter triplets: each training batch embeds P users x G genuine trials
    (plus their impostor trials), then for every genuine anchor we pick
      - positive: the same user's trial that looks LEAST like the anchor
      - negative: a negative farther than the positive but within the margin. Targeted impostors (same user's false_data)
        are preferred; other users' trials fill the rest.
    Why semi-hard: random negatives give zero loss (no learning), while
    the very hardest negatives make training unstable. Semi-hard is the
    middle ground that keeps every update useful.
  * Attack mix (--target_frac, default 0.5): about half the negatives are
    targeted impostors, half are other users. Both threat models stay
    represented. Mining uses TRAIN users only, never val/test.
  * Same safety rules as Exp02: best checkpoint picked on validation AUC,
    threshold from validation only, test evaluated once at the end.
  * Own cache file (kmt_cache_v3.pkl) with a settings check, so the new
    longer-window preprocessing can never silently reuse the old cache.
    Saves to kmt_multimodal_siamese_exp03.pth.

Usage (in Colab):
  !python train_exp03.py --data /content/raw_kmt_dataset \\
      --epochs 35 --steps 32 --P 16 --G 4 --K 5
"""
import argparse
from hashlib import sha256
import json
import random
import time
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
import torch.optim as optim

from dataset_v2 import load_kmt_dataset_v2, KEY_MAX, MOUSE_MAX
from model_v2 import MultimodalBiometricEncoderV2
from train import compute_eer

def build_index_v2(samples):
    gen, imp = {}, {}
    for s in samples:
        gen.setdefault(s.user_idx, [])
        imp.setdefault(s.user_idx, [])
        (gen if s.is_genuine else imp)[s.user_idx].append(s)
    users = [u for u in gen if len(gen[u]) >= 2]
    return gen, imp, users


def embed_pool(model, keys, mouse, key_len, mouse_len):
    return model(keys, mouse, key_len, mouse_len)


@torch.no_grad()
def evaluate_few_shot_v2(model, samples, K=5, device="cpu"):
    model.eval()
    users = {}
    for s in samples:
        users.setdefault(s.user_idx, {"gen": [], "imp": []})[
            "gen" if s.is_genuine else "imp"].append(s)
    y, sc = [], []

    def emb(L):
        return model(torch.stack([s.key_matrix for s in L]).to(device),
                     torch.stack([s.mouse_matrix for s in L]).to(device),
                     torch.tensor([s.key_len for s in L],
                                  dtype=torch.long, device=device),
                     torch.tensor([s.mouse_len for s in L],
                                  dtype=torch.long, device=device))

    for d in users.values():
        if len(d["gen"]) < K + 1 or not d["imp"]:
            continue
        c = F.normalize(emb(d["gen"][:K]).mean(0, keepdim=True), dim=-1)
        sg = (emb(d["gen"][K:]) @ c.t()).squeeze(-1).cpu().numpy()
        si = (emb(d["imp"]) @ c.t()).squeeze(-1).cpu().numpy()
        sc += list(sg) + list(si)
        y += [1] * len(sg) + [0] * len(si)
    return np.array(y), np.array(sc)


def mine_batch(model, index, P: int, G: int, margin: float,
               target_frac: float, device):
    """Build one triplet batch, picking the most useful (semi-hard) negatives.

    Only TRAIN users are ever used here. Distances are measured without
    tracking gradients; the returned triplets are then re-embedded WITH
    gradients for the actual learning step.
    Returns stacked anchor/positive/negative tensors plus their lengths,
    and the fraction of negatives that are targeted impostors.
    """
    gen, imp, users = index
    chosen = random.sample(users, min(P, len(users)))
    # Collect G genuine trials per user, plus up to G impostor trials each.
    # role 0 = genuine trial, role 1 = targeted impostor trial.
    items = []
    for u in chosen:
        gs = random.sample(gen[u], min(G, len(gen[u])))
        items += [(s, u, 0) for s in gs]
        if imp.get(u):
            fs = random.sample(imp[u], min(G, len(imp[u])))
            items += [(s, u, 1) for s in fs]
    K = torch.stack([s.key_matrix for s, _, _ in items]).to(device)
    M = torch.stack([s.mouse_matrix for s, _, _ in items]).to(device)
    KL = torch.tensor([s.key_len for s, _, _ in items],
                      dtype=torch.long, device=device)
    ML = torch.tensor([s.mouse_len for s, _, _ in items],
                      dtype=torch.long, device=device)
    UU = torch.tensor([u for _, u, _ in items], device=device)
    RR = torch.tensor([r for _, _, r in items], device=device)
    with torch.no_grad():
        model.eval()
        Z = model(K, M, KL, ML)  # embeddings are L2-normalized, so closer = more similar
        D = torch.cdist(Z, Z, p=2)  # pairwise distances between every trial in the batch
    model.train()
    A, P_, N = [], [], []
    n_target = 0
    order = torch.randperm(len(items)).tolist()
    for i in order:
        if RR[i].item() != 0:
            continue  # only genuine trials can be anchors
        u = UU[i].item()
        pos = ((UU == u) & (RR == 0)).nonzero().flatten().tolist()
        pos = [j for j in pos if j != i]
        if not pos:
            continue
        # Positive = the same-user trial furthest from the anchor (the one the model confuses most).
        p = max(pos, key=lambda j: D[i, j].item())
        d_ap = D[i, p].item()
        # Negative candidates: targeted impostors first (same user, role 1),
        # other users' genuine trials second.
        targ = ((UU == u) & (RR == 1)).nonzero().flatten().tolist()
        cross = ((UU != u) & (RR == 0)).nonzero().flatten().tolist()
        want_target = (random.random() < target_frac) and targ
        cand = targ if want_target else cross
        if not cand:  # if the preferred pool is empty, use whichever pool has trials
            cand = cross if cross else targ
        if not cand:
            continue
        # Semi-hard pick: a negative that is further than the positive but within
        # one margin of it (confusing, yet learnable). If none qualifies, take the
        # closest available negative so the anchor still teaches something.
        semi = [j for j in cand if d_ap < D[i, j].item() < d_ap + margin]
        n = min(semi, key=lambda j: D[i, j].item()) if semi else \
            min(cand, key=lambda j: D[i, j].item())
        if (UU[n].item() == u and RR[n].item() == 1):
            n_target += 1
        A.append(i)
        P_.append(p)
        N.append(n)
    if not A:
        return None
    get = lambda idx, T: T[idx]
    ai = torch.tensor(A, device=device)
    pi = torch.tensor(P_, device=device)
    ni = torch.tensor(N, device=device)
    return (get(ai, K), get(ai, M), get(ai, KL), get(ai, ML),
            get(pi, K), get(pi, M), get(pi, KL), get(pi, ML),
            get(ni, K), get(ni, M), get(ni, KL), get(ni, ML),
            n_target / len(A))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="/content/raw_kmt_dataset")
    ap.add_argument("--epochs", type=int, default=35)
    ap.add_argument("--steps", type=int, default=32)
    ap.add_argument("--P", type=int, default=16, help="users per mining batch")
    ap.add_argument("--G", type=int, default=4, help="genuine trials per user")
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--margin", type=float, default=0.5)
    ap.add_argument("--target_frac", type=float, default=0.5)
    ap.add_argument("--K", type=int, default=5)
    ap.add_argument("--eval_every", type=int, default=1)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--output-dir", type=Path)
    ap.add_argument("--architecture", choices=("v2", "packed"), default="v2")
    ap.add_argument("--fusion", choices=("uniform", "quality"), default="uniform")
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--eval-test", action="store_true")
    ap.add_argument("--app-repo", type=Path, default=Path(__file__).resolve().parent.parent /
                    "behavioral-biometric-authentication")
    a = ap.parse_args()
    if min(a.epochs, a.steps, a.eval_every, a.threads) < 1 or a.P < 2 or a.G < 2:
        ap.error("positive run sizes are required, with at least two users and two genuine trials")
    if not 1 <= a.K <= 9 or not 0 <= a.target_frac <= 1 or a.lr <= 0 or a.margin <= 0:
        ap.error("invalid enrollment count, target fraction, learning rate or margin")
    output = a.output_dir or Path("runs") / datetime.now(timezone.utc).strftime("exp03-%Y%m%dT%H%M%S%fZ")
    if output.exists():
        ap.error("output directory already exists")
    torch.set_num_threads(a.threads)

    random.seed(a.seed)
    np.random.seed(a.seed)
    torch.manual_seed(a.seed)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"[*] Exp03 device: {device}")

    raw = Path(a.data)
    files = sorted(raw.glob("raw_kmt_user_*.json"))
    if len(files) != 88:
        ap.error("expected all 88 KMT account files")
    data_hash = sha256()
    for file in files:
        data_hash.update(file.name.encode())
        data_hash.update(sha256(file.read_bytes()).digest())
    all_samples, _ = load_kmt_dataset_v2(raw)
    output.mkdir(parents=True, exist_ok=False)
    best_path = output / "best.pth"
    # This is account-owner-disjoint. The raw data does not identify actual
    # typists for targeted impostor recordings.
    all_users = sorted({s.user_idx for s in all_samples})
    random.shuffle(all_users)
    n = len(all_users)
    n_tr, n_va = int(n * 52 / 88), int(n * 16 / 88)
    tr = set(all_users[:n_tr])
    va = set(all_users[n_tr:n_tr + n_va])
    te = set(all_users[n_tr + n_va:])
    pick = lambda S: [s for s in all_samples if s.user_idx in S]
    train_s, val_s, test_s = pick(tr), pick(va), pick(te)
    print(f"[*] Split: {len(tr)} train | {len(va)} val | {len(te)} test users (account-owner-disjoint; actual typist overlap unknown)")

    index = build_index_v2(train_s)
    if a.architecture == "packed":
        sys.path.insert(0, str(a.app_repo.resolve()))
        from ml.browser_v1.encoder import BehavioralEncoder

        model = BehavioralEncoder(key_features=4, fusion=a.fusion).to(device)
    else:
        model = MultimodalBiometricEncoderV2(128).to(device)
    opt = optim.AdamW(model.parameters(), lr=a.lr, weight_decay=1e-4)
    sched = optim.lr_scheduler.CosineAnnealingLR(opt, T_max=a.epochs)
    loss_fn = nn.TripletMarginLoss(margin=a.margin, p=2.0)

    print("\n" + "=" * 66 + "\n  EXP03: MASKED ENCODER + IMPOSTOR-AWARE MINING\n" + "=" * 66)
    best_auc, best_ep = -1.0, -1
    history = []
    for ep in range(1, a.epochs + 1):
        te0 = time.time()
        model.train()
        losses, tfrac = [], []
        for _ in range(a.steps):
            out = mine_batch(model, index, a.P, a.G, a.margin, a.target_frac, device)
            if out is None:
                continue
            (ak, am, akl, aml, pk, pm, pkl, pml,
             nk, nm, nkl, nml, tf) = out
            B = ak.size(0)
            z = embed_pool(model, torch.cat([ak, pk, nk]), torch.cat([am, pm, nm]),
                           torch.cat([akl, pkl, nkl]), torch.cat([aml, pml, nml]))
            loss = loss_fn(z[:B], z[B:2 * B], z[2 * B:])
            opt.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            losses.append(loss.item())
            tfrac.append(tf)
        sched.step()
        msg = (f"Epoch [{ep:02d}/{a.epochs:02d}] Loss: {float(np.mean(losses)):.4f} "
               f"| tgtNeg: {float(np.mean(tfrac)):.2f}")
        if ep % a.eval_every == 0 or ep == a.epochs:
            yv, sv = evaluate_few_shot_v2(model, val_s, a.K, device)
            eer, _, auc = compute_eer(yv, sv)
            msg += f" | Val EER: {eer*100:5.2f}% | Val AUC: {auc:.3f}"
            history.append({"epoch": ep, "val_auc": auc, "val_eer": eer,
                            "targeted_negative_fraction": float(np.mean(tfrac))})
            if auc > best_auc:
                best_auc, best_ep = auc, ep
                torch.save(model.state_dict(), best_path)
        print(msg + f" | lr {opt.param_groups[0]['lr']:.2e} | {time.time()-te0:.1f}s",
              flush=True)

    model.load_state_dict(torch.load(best_path, map_location=device, weights_only=True))
    print(f"[*] Restored best-val checkpoint: epoch {best_ep} (val AUC {best_auc:.4f})")
    yv, sv = evaluate_few_shot_v2(model, val_s, a.K, device)
    v_eer, thr_val, v_auc = compute_eer(yv, sv)
    report = {
        "architecture": a.architecture, "fusion": a.fusion, "device": device,
        "pytorch": torch.__version__, "settings": vars(a), "dataset_sha256": data_hash.hexdigest(),
        "weight_sha256": sha256(best_path.read_bytes()).hexdigest(),
        "protocol": "historical-fixed-enrollment-owner-disjoint",
        "actual_typist_overlap": "unknown",
        "split": {"train": sorted(tr), "validation": sorted(va), "test": sorted(te)},
        "windows": [KEY_MAX, MOUSE_MAX], "history": history,
        "best_epoch": best_ep, "validation": {"eer": v_eer, "auc": v_auc, "threshold": thr_val},
    }
    if a.eval_test:
        yt, st = evaluate_few_shot_v2(model, test_s, a.K, device)
        t_eer, _, t_auc = compute_eer(yt, st)
        report["test"] = {"eer": t_eer, "auc": t_auc,
                          "far": float(np.mean(st[yt == 0] >= thr_val)),
                          "frr": float(np.mean(st[yt == 1] < thr_val))}
    (output / "run.json").write_text(json.dumps(report, indent=2, default=str) + "\n",
                                     encoding="utf-8")
    print(f"[*] Run saved at {output}")


if __name__ == "__main__":
    main()
