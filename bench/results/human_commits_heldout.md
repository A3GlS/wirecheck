# wirecheck false-alarm study on human commits

Manifest: `bench/data/human_heldout.jsonl` (560 commits); wirecheck fingerprint(s): 71ed9698d4ad52ba

## Commits flagged

| repo | commits | ok | failed | not run | >=1 error (false-alarm proxy) | >=1 error, commits touching non-test .py | >=1 finding (any) | findings / commit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| django/django | 77 | 23 | 0 | 54 | 4.3% [0.8, 21.0] (1/23) | 0.0% [0.0, 17.6] (0/18) | 8.7% [2.4, 26.8] (2/23) | 0.09 [0.00, 0.20] |
| encode/httpx | 68 | 32 | 0 | 36 | 0.0% [0.0, 10.7] (0/32) | 0.0% [0.0, 11.7] (0/29) | 12.5% [5.0, 28.1] (4/32) | 0.25 [0.00, 0.53] |
| fastapi/fastapi | 65 | 30 | 0 | 35 | 0.0% [0.0, 11.4] (0/30) | 0.0% [0.0, 11.7] (0/29) | 23.3% [11.8, 40.9] (7/30) | 1.17 [0.30, 2.03] |
| pallets/click | 68 | 30 | 0 | 38 | 0.0% [0.0, 11.4] (0/30) | 0.0% [0.0, 11.4] (0/30) | 13.3% [5.3, 29.7] (4/30) | 1.50 [0.00, 3.99] |
| pallets/flask | 67 | 28 | 0 | 39 | 0.0% [0.0, 12.1] (0/28) | 0.0% [0.0, 14.9] (0/22) | 14.3% [5.7, 31.5] (4/28) | 0.25 [0.00, 0.51] |
| psf/requests | 71 | 28 | 0 | 43 | 0.0% [0.0, 12.1] (0/28) | 0.0% [0.0, 14.3] (0/23) | 0.0% [0.0, 12.1] (0/28) | 0.00 [0.00, 0.00] |
| pydantic/pydantic | 77 | 36 | 0 | 41 | 5.6% [1.5, 18.1] (2/36) | 4.3% [0.8, 21.0] (1/23) | 8.3% [2.9, 21.8] (3/36) | 4.11 [0.00, 12.06] |
| python-poetry/poetry | 67 | 33 | 0 | 34 | 0.0% [0.0, 10.4] (0/33) | 0.0% [0.0, 13.3] (0/25) | 3.0% [0.5, 15.3] (1/33) | 0.03 [0.00, 0.09] |
| ALL | 560 | 240 | 0 | 320 | 1.2% [0.4, 3.6] (3/240) | 0.5% [0.1, 2.8] (1/199) | 10.4% [7.2, 14.9] (25/240) | 1.02 [0.00, 2.26] |

## By rule

| rule | family | findings | errors | % commits with this error |
| --- | --- | --- | --- | --- |
| WC202 | interface | 6 | 6 | 0.4% [0.1, 2.3] (1/240) |
| WC203 | interface | 1 | 1 | 0.4% [0.1, 2.3] (1/240) |
| WC104 | existence | 1 | 1 | 0.4% [0.1, 2.3] (1/240) |
| WC201 | interface | 1 | 1 | 0.4% [0.1, 2.3] (1/240) |
| WC403 | honesty | 218 | 0 | 0.0% [0.0, 1.6] (0/240) |
| WC302 | wiring | 8 | 0 | 0.0% [0.0, 1.6] (0/240) |
| WC307 | wiring | 6 | 0 | 0.0% [0.0, 1.6] (0/240) |
| WC504 | style | 4 | 0 | 0.0% [0.0, 1.6] (0/240) |
| WC306 | wiring | 1 | 0 | 0.0% [0.0, 1.6] (0/240) |

## By family: % of commits with >=1 error

| family | % commits |
| --- | --- |
| existence | 0.4% [0.1, 2.3] (1/240) |
| interface | 0.8% [0.2, 3.0] (2/240) |
| wiring | 0.0% [0.0, 1.6] (0/240) |
| honesty | 0.0% [0.0, 1.6] (0/240) |
| style | 0.0% [0.0, 1.6] (0/240) |

Labelling sample: 9 error-level findings written to `/tmp/results-human-heldout.csv` (seed 2026).
