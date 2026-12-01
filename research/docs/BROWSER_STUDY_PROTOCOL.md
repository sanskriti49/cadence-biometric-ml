# Volunteer browser study

The study asks whether a small set of practice recordings provides a useful behavioral risk signal. Explain that the score is probabilistic and is not used to grant account access. Use a private study directory, fictitious tasks and random codes.

## Exploratory schedule

Recruit **36 volunteers** if feasible. Set the roster, split, primary outcome, enrollment sizes and calibration FAR before collection. With the default split this gives 22 training, seven validation and seven test participants. Treat results from the small held-out cohorts as exploratory.

| Visit | Spacing | Task per volunteer |
| --- | --- | --- |
| 1 | Initial visit | Five genuine enrollment attempts as their assigned account |
| 2 | At least 24 hours later, ideally 24–72 hours | Five more genuine enrollment attempts, with conditions matched to Visit 1 |
| 3 | At least 24 hours after the last enrollment day | Four later genuine attempts and four controlled targeted attempts |
| 4 | Ideally 5–14 days after initial enrollment | Four later genuine attempts, four targeted attempts and one explicit autofill or pasted-input condition |

Each enrollment visit contains three desktop multimodal, one keyboard-only and one pointer-only attempt. Each ordinary probe block contains two desktop multimodal, one keyboard-only and one pointer-only attempt. Balance device types across people. For a planned device-change arm, label the condition and preserve an ordinary comparison block. The collector's condition field is self-reported. Use exactly two practice runs per block, regardless of whether the volunteer plays their own account or their assigned other account. The task order reverses across probe visits. Invite volunteers to skip a condition or use an accessibility aid and report that separately.

## Operator instructions

1. Describe the purpose, data fields, who can access exports, the retention deadline and the private withdrawal contact before sending participant cards. Obtain explicit consent. Do not put real account names, payment information or contact details in the recording application.
2. From the app repo, generate the split and one local task card per participant.

   ```powershell
   python -m ml.browser_v1.study_admin cards --count 36 --seed 42 --directory data/datasets/study-plan
   ```

   Keep the split manifest and give each volunteer only their card. Keep the contact-to-code roster separately with limited access. The generator pairs volunteers **within** their partition. A code identifies a study assignment only.
3. Give participants the corresponding visit number and date. At `/study`, they load their card, choose the visit and task, read the privacy statement, opt in, and complete two practice runs. For desktop trials, they type the displayed fictional phrase and move between its targets. For single-modality trials they follow the mode shown. The tab reports weak inputs before saving ordinary attempts. Sparse signals remain exportable in the designated touch or autofill blocks. They can discard an attempt, clear buffered records, or download their tab's JSONL when finished.
4. Merge the authorized exports into a private UTF-8 JSONL file. Run a completeness report and then strict validation. Correct acquisition problems from the schedule and documented data rules. A participant can be asked to repeat a missing visit. Keep exclusions and reasons next to the immutable analysis copy.

   ```powershell
   python -m ml.browser_v1.study_admin inspect --recordings recordings.jsonl --plan split.json --output completeness.json
   python -m ml.browser_v1.research validate --recordings recordings.jsonl --plan split.json
   ```

5. For withdrawal, remove records with that participant in either actual-typist or claimed-account role and review the derived report for gaps. Remove the original exports, associated copies and superseded model artifacts per the stated study policy. Run strict validation again. Participants with invalid pair assignments may need a newly planned follow-up cohort. Preserve preassigned partitions during the current analysis.

   ```powershell
   python -m ml.browser_v1.study_admin withdraw --recordings recordings.jsonl --plan split.json --participant $withdrawnStudyId --output data/datasets/study-filtered
   ```

Study files are sensitive even with random labels. Keep them out of Git and ordinary logs. Exported research projections and account-level tables should have the same access controls. The collector keeps temporary recordings in the tab. Once a download has been shared, deletion from the tab affects only local memory.

## FAR evidence and interpretation

A zero-failure one-sided 95% binomial upper bound requires roughly **59, 299, 2,995 or 29,956 independent impostor trials** to support FAR bounds of 5%, 1%, 0.1% or 0.01%, respectively. These follow from `ceil(log(.05)/log(1-target_FAR))`. Nonzero failures and participant/device clustering raise evidence needs. Count actual actors, claimed accounts, and repeat attempts. Build intervals that respect clustered attempts and evaluate a fresh cohort at operating points chosen on validation.

Seven test accounts with eight targeted attempts each supply about 56 nominal attempts. Treat this exploratory schedule as a feasibility, variability and usability study. Power a security validation study using the observed distribution and effect of repeated actors, and separately test hardware unfamiliarity and independent step-up completion. A real takeover-latency experiment also needs separately consented, prospectively labeled transitions within ordered sessions. Ordinary study visits measure windows from known genuine or controlled impostor roles.
