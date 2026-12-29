# Testing Cadence with real people

This test answers two questions the public dataset can't:

1. When someone else takes over a signed-in session, how often and how quickly does Cadence lock it?
2. How often does Cadence wrongly lock out the real owner?

**You need:** 12 adults, one laptop, and two visits of about 40 minutes per person, on different days. Use the same laptop, keyboard and mouse for everyone, on both visits.

## Decide what counts as success first

Write these down before the first session and don't change them afterwards. They apply to the 8 people in the test group, who give 16 owner-only runs and 16 takeover runs.

| Question | Ready for a small pilot if |
|---|---|
| Takeovers locked | At least 12 of 16 |
| Median time to lock, normal-pace takeovers | 2 minutes or less |
| Owner-only runs wrongly locked | At most 1 of 16 |
| Intruder saved a note without the passkey | Never |
| People who could finish setup | At least 11 of all 12 |

Passing means Cadence is ready for a small pilot. It doesn't prove a precise accuracy: even 0 wrong lockouts in 16 runs is consistent with a true rate of up to about 17%.

## Who does what

Four people help check the settings (`p-cal1` to `p-cal4`). Eight people are the real test (`p-test1` to `p-test8`). Never mix the two groups. Each person is an owner in their own sessions and an intruder in someone else's.

| Owner | Intruder, visit 1 | Intruder, visit 2 |
|---|---|---|
| p-cal1 | p-cal2 | p-cal3 |
| p-cal2 | p-cal3 | p-cal4 |
| p-cal3 | p-cal4 | p-cal1 |
| p-cal4 | p-cal1 | p-cal2 |
| p-test1 | p-test2 | p-test3 |
| p-test2 | p-test3 | p-test4 |
| p-test3 | p-test4 | p-test5 |
| p-test4 | p-test5 | p-test6 |
| p-test5 | p-test6 | p-test7 |
| p-test6 | p-test7 | p-test8 |
| p-test7 | p-test8 | p-test1 |
| p-test8 | p-test1 | p-test2 |

Finish both visits for the `p-cal` group before starting the `p-test` group. Keep the list of real names and codes on paper or in a private file, never in the app.

## Ask for consent

Read this out, and only continue if the person agrees:

> This tests whether an app can recognise people by how they type and move the mouse. It records timing and pointer movement, not which keys you press. Notes are only stored if you save them, so please write made-up text with nothing personal. Your results are stored under a code, not your name. You can stop at any time, and I'll delete your data. I'll delete everything by [date].

## Set up the laptop

In PowerShell, from the project folder:

```powershell
New-Item -ItemType Directory -Force study-private/friends/calibration, study-private/friends/test, study-private/friends/excluded
```

```powershell
$env:BBA_RESEARCH_MODE="true"; .venv\Scripts\python scripts\start_cadence.py
```

Open <http://localhost:5193>. You are the operator: you enter the codes, press the study buttons, and confirm passkeys with your own Windows PIN. Nobody else should know that PIN. Do one full practice session yourself before inviting anyone.

## Starting a run

Every run needs a fresh sign-in, and must start **before the first 15-second check finishes**:

1. Sign out, then sign in as the owner.
2. Straight away, open **Research tools**, then **Participant study**.
3. Enter the owner code. For a takeover run, also enter the intruder code. Leave it blank for an owner-only run.
4. Choose **Calibration** for `p-cal` people or **Held-out test** for `p-test` people, and press **Start run**.

If it says "Sign out and back in", you were too slow. Do exactly that and try again.

## Visit 1

1. **Set up (about 5 minutes).** Create an account and passkey for the owner. They write freely until both typing and pointer samples are complete.
2. **Owner-only run (10 minutes).** The owner writes, edits and uses the mouse normally. Press **Finish run**, then **Download results**.
3. **Takeover run, normal pace.** The owner works for 2 minutes. Press **Mark handover**, and the intruder sits down and writes normally. Stop when it locks, or after 8 minutes by pressing **Finish run**.
4. During the takeover, ask the intruder to try saving the note once. The passkey prompt should stop them. Cancel it.

## Visit 2, at least one day later

Don't repeat the setup. Changes from day to day are part of the test.

1. **Owner-only run (10 minutes)**, as before.
2. **Takeover run, slow pace.** The owner works for 2 minutes. Press **Mark handover**. The intruder types for about 20 seconds, rests for about a minute, and repeats. Stop when it locks, or after 12 minutes. This checks the slow-intruder fix.

## When it locks

A lock ends the run automatically. Note which screen appeared, confirm with the passkey, open **Research tools** again and press **Download results**.

| What happened | What to do |
|---|---|
| "Let's confirm it's you" after the handover | Success. Keep the file |
| "Let's confirm it's you" in an owner-only run | A wrong lockout. **Keep the file**, and don't repeat the run |
| Any lock before you pressed **Mark handover** | Count it by hand as a wrong lockout. Put the file in `excluded`, then repeat the run |
| "Welcome back" (the session was idle) | Put the file in `excluded` and repeat. Nobody should pause for close to 10 minutes |
| The lock mentions repeated or machine-generated activity | Count it by hand. Put the file in `excluded`, then repeat the run |

Don't repeat a run just because the result was bad. That would make Cadence look better than it is.

Save the other files in `study-private/friends/calibration` or `study-private/friends/test`. Git ignores this folder. The files hold scores and times, not text or raw typing.

Keep one line per run in a notebook:

`date | owner | intruder | owner-only, normal or slow | locked? which screen | minutes to lock | anything unusual`

## Work out the results

**After the calibration group finishes:**

```powershell
.venv\Scripts\python -m research.browser.takeover_evaluation calibrate --runs study-private/friends/calibration --max-control-frr 0.1 --policy-out study-private/friends/policy.json --output study-private/friends/calibration.json
```

Open `policy.json`. If `suspicious_below` is `0.34`, change nothing. If it differs, stop Cadence and restart it with the new settings before the test group begins:

```powershell
$env:BBA_RESEARCH_MODE="true"; $env:BBA_POLICY_PATH="study-private/friends/policy.json"; .venv\Scripts\python scripts\start_cadence.py
```

If it reports that no cutoff met the target, owners were locked out too often at every setting. Stop and look into that before testing more people.

**After the test group finishes:**

```powershell
.venv\Scripts\python -m research.browser.takeover_evaluation evaluate --runs study-private/friends/test --calibration study-private/friends/calibration.json --output study-private/friends/report.json
```

Then compare these with your success table:

| In `report.json` | Meaning |
|---|---|
| `detected_takeovers` out of `takeover_sessions` | Takeovers locked |
| `control_session_frr` × `control_sessions` | Owner-only runs wrongly locked |
| `evidence.genuine.coverage` | Share of owner checks with enough activity to score |

- **Time to lock:** `detection_delay_seconds` mixes both paces, so use your notebook to work out the normal-pace median.
- **Early lockouts:** add any wrong lockouts you counted by hand, and report them next to the 16 planned runs.
- **"Live step-up history differs":** an idle or machine-activity lock is still in the folder. Move that file to `excluded`.
- Neither command overwrites an existing result, so use a new filename each time.

## What to do with the answer

| Result | Next step |
|---|---|
| Everything passes | Deploy for a small group using the [deployment guide](DEPLOYMENT.md), with research mode **off** |
| Too many missed takeovers | Compare the normal and slow runs, and check how many checks were scored |
| Too many wrong lockouts | Compare visit 1 with visit 2. If visit 2 is much worse, people's rhythm shifts between days, and setup should include samples from two days |
| Setup often fails | Fix setup before anything else |

Don't adjust settings using the test group's results and then quote those same results. Any change needs new people.

## Clean up

For anyone who withdraws, and for everyone on the promised date: sign in as them, go to **Settings**, choose **Delete my rhythm**, and confirm with the passkey. This removes their rhythm, checks, runs and note. Their username stays, so use a code rather than a real name when creating accounts. Then delete their downloaded files.

The older, larger [volunteer protocol](../research/docs/BROWSER_STUDY_PROTOCOL.md) is for a formal research study. You don't need it for this test.
