# Error analysis: DeepSeek-V4.1-Flash

## Noise floor (no prompt)

- multi_turn_base: 24/80 examples change score between repeats
- irrelevance: 12/96 examples change score between repeats

### Examples helped vs none: multi_turn_base

| Method | Helped | Stable fixes (0/n → n/n) |
| --- | ---: | ---: |
| bfcl | 15 | 1 |
| gepa_inspired | 27 | 3 |
| gepa_full | 28 | 4 |
| opro | 24 | 2 |
| two_stage, autoindex_on_two_stage | 30 | 6 |
| autoindex | 20 | 1 |
| autoindex_transfer | 11 | 0 |
| autoindex_on_gepa | 26 | 4 |
| gepa_autoindex | 30 | 2 |

Examples helped by exactly k methods: k=1: 2, k=4: 5, k=5: 4, k=6: 7, k=7: 10, k=8: 6, k=9: 1

Pairwise Jaccard of the helped sets (1 = the methods help the same examples):

- bfcl / gepa_inspired: 0.35
- bfcl / gepa_full: 0.39
- bfcl / opro: 0.44
- bfcl / two_stage, autoindex_on_two_stage: 0.50
- bfcl / autoindex: 0.30
- bfcl / autoindex_transfer: 0.44
- bfcl / autoindex_on_gepa: 0.41
- bfcl / gepa_autoindex: 0.41
- gepa_inspired / gepa_full: 0.67
- gepa_inspired / opro: 0.59
- gepa_inspired / two_stage, autoindex_on_two_stage: 0.78
- gepa_inspired / autoindex: 0.68
- gepa_inspired / autoindex_transfer: 0.31
- gepa_inspired / autoindex_on_gepa: 0.71
- gepa_inspired / gepa_autoindex: 0.73
- gepa_full / opro: 0.68
- gepa_full / two_stage, autoindex_on_two_stage: 0.76
- gepa_full / autoindex: 0.50
- gepa_full / autoindex_transfer: 0.30
- gepa_full / autoindex_on_gepa: 0.80
- gepa_full / gepa_autoindex: 0.71
- opro / two_stage, autoindex_on_two_stage: 0.69
- opro / autoindex: 0.52
- opro / autoindex_transfer: 0.21
- opro / autoindex_on_gepa: 0.67
- opro / gepa_autoindex: 0.64
- two_stage, autoindex_on_two_stage / autoindex: 0.52
- two_stage, autoindex_on_two_stage / autoindex_transfer: 0.32
- two_stage, autoindex_on_two_stage / autoindex_on_gepa: 0.70
- two_stage, autoindex_on_two_stage / gepa_autoindex: 0.82
- autoindex / autoindex_transfer: 0.19
- autoindex / autoindex_on_gepa: 0.53
- autoindex / gepa_autoindex: 0.52
- autoindex_transfer / autoindex_on_gepa: 0.32
- autoindex_transfer / gepa_autoindex: 0.28
- autoindex_on_gepa / gepa_autoindex: 0.65

### Examples helped vs none: irrelevance

| Method | Helped | Stable fixes (0/n → n/n) |
| --- | ---: | ---: |
| bfcl | 20 | 5 |
| gepa_inspired | 23 | 6 |
| gepa_full | 24 | 9 |
| opro | 23 | 9 |
| two_stage, autoindex_on_two_stage | 23 | 7 |
| autoindex | 17 | 4 |
| autoindex_transfer | 9 | 0 |
| autoindex_on_gepa | 24 | 12 |
| gepa_autoindex | 24 | 11 |

Examples helped by exactly k methods: k=2: 1, k=3: 1, k=5: 1, k=6: 1, k=7: 5, k=8: 8, k=9: 8

Pairwise Jaccard of the helped sets (1 = the methods help the same examples):

- bfcl / gepa_inspired: 0.87
- bfcl / gepa_full: 0.83
- bfcl / opro: 0.87
- bfcl / two_stage, autoindex_on_two_stage: 0.79
- bfcl / autoindex: 0.76
- bfcl / autoindex_transfer: 0.38
- bfcl / autoindex_on_gepa: 0.83
- bfcl / gepa_autoindex: 0.83
- gepa_inspired / gepa_full: 0.96
- gepa_inspired / opro: 1.00
- gepa_inspired / two_stage, autoindex_on_two_stage: 0.92
- gepa_inspired / autoindex: 0.74
- gepa_inspired / autoindex_transfer: 0.39
- gepa_inspired / autoindex_on_gepa: 0.96
- gepa_inspired / gepa_autoindex: 0.88
- gepa_full / opro: 0.96
- gepa_full / two_stage, autoindex_on_two_stage: 0.88
- gepa_full / autoindex: 0.71
- gepa_full / autoindex_transfer: 0.38
- gepa_full / autoindex_on_gepa: 1.00
- gepa_full / gepa_autoindex: 0.92
- opro / two_stage, autoindex_on_two_stage: 0.92
- opro / autoindex: 0.74
- opro / autoindex_transfer: 0.39
- opro / autoindex_on_gepa: 0.96
- opro / gepa_autoindex: 0.88
- two_stage, autoindex_on_two_stage / autoindex: 0.67
- two_stage, autoindex_on_two_stage / autoindex_transfer: 0.39
- two_stage, autoindex_on_two_stage / autoindex_on_gepa: 0.88
- two_stage, autoindex_on_two_stage / gepa_autoindex: 0.88
- autoindex / autoindex_transfer: 0.53
- autoindex / autoindex_on_gepa: 0.71
- autoindex / gepa_autoindex: 0.71
- autoindex_transfer / autoindex_on_gepa: 0.38
- autoindex_transfer / gepa_autoindex: 0.38
- autoindex_on_gepa / gepa_autoindex: 0.92

## Irrelevance

7 examples that `none` misses at least once are right in every repeat under every method.
4 examples are missed at least once under every method (no method reliably declines):

- `irrelevance_165`: What type of instrument is a cello?
- `irrelevance_223`: Find a bakery that sells sourdough bread in Chicago.
- `irrelevance_239`: Find the distance in kilometers from San Francisco to Los Angeles.
- `irrelevance_27`: What will be the energy needed to increase the temperature of 3 kg of water by 4 degrees Celsius?

## Multi-turn failures in the traces run

BFCL error type per method (failed rollouts):

| Method | unknown | Total |
| --- | ---: | ---: |
| autoindex | 28 | 28 |
| bfcl | 23 | 23 |
| gepa_autoindex | 18 | 18 |
| none | 30 | 30 |
| opro | 21 | 21 |
| two_stage, autoindex_on_two_stage | 14 | 14 |
| gepa_inspired | 14 | 14 |
| gepa_full | 17 | 17 |
| autoindex_on_gepa | 18 | 18 |
| autoindex_transfer | 25 | 25 |
