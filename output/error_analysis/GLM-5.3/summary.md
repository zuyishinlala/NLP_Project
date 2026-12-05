# Error analysis: GLM-5.3

## Noise floor (no prompt)

- multi_turn_base: 16/80 examples change score between repeats
- irrelevance: 4/96 examples change score between repeats

### Examples helped vs none: multi_turn_base

| Method | Helped | Stable fixes (0/n → n/n) |
| --- | ---: | ---: |
| bfcl | 11 | 0 |
| gepa_inspired | 16 | 1 |
| gepa_full | 15 | 4 |
| opro | 11 | 0 |
| two_stage | 5 | 0 |
| autoindex | 14 | 0 |
| autoindex_transfer | 12 | 0 |
| autoindex_on_gepa | 18 | 3 |
| gepa_autoindex | 19 | 2 |

Examples helped by exactly k methods: k=1: 1, k=2: 1, k=3: 4, k=4: 3, k=5: 2, k=6: 3, k=7: 2, k=8: 2, k=9: 4

Pairwise Jaccard of the helped sets (1 = the methods help the same examples):

- bfcl / gepa_inspired: 0.50
- bfcl / gepa_full: 0.44
- bfcl / opro: 0.47
- bfcl / two_stage: 0.45
- bfcl / autoindex: 0.47
- bfcl / autoindex_transfer: 0.64
- bfcl / autoindex_on_gepa: 0.45
- bfcl / gepa_autoindex: 0.50
- gepa_inspired / gepa_full: 0.48
- gepa_inspired / opro: 0.69
- gepa_inspired / two_stage: 0.31
- gepa_inspired / autoindex: 0.58
- gepa_inspired / autoindex_transfer: 0.65
- gepa_inspired / autoindex_on_gepa: 0.55
- gepa_inspired / gepa_autoindex: 0.75
- gepa_full / opro: 0.53
- gepa_full / two_stage: 0.25
- gepa_full / autoindex: 0.71
- gepa_full / autoindex_transfer: 0.50
- gepa_full / autoindex_on_gepa: 0.74
- gepa_full / gepa_autoindex: 0.70
- opro / two_stage: 0.45
- opro / autoindex: 0.67
- opro / autoindex_transfer: 0.64
- opro / autoindex_on_gepa: 0.53
- opro / gepa_autoindex: 0.58
- two_stage / autoindex: 0.36
- two_stage / autoindex_transfer: 0.42
- two_stage / autoindex_on_gepa: 0.28
- two_stage / gepa_autoindex: 0.26
- autoindex / autoindex_transfer: 0.62
- autoindex / autoindex_on_gepa: 0.60
- autoindex / gepa_autoindex: 0.65
- autoindex_transfer / autoindex_on_gepa: 0.43
- autoindex_transfer / gepa_autoindex: 0.63
- autoindex_on_gepa / gepa_autoindex: 0.68

### Examples helped vs none: irrelevance

| Method | Helped | Stable fixes (0/n → n/n) |
| --- | ---: | ---: |
| bfcl | 6 | 1 |
| gepa_inspired | 18 | 11 |
| gepa_full | 13 | 5 |
| opro | 19 | 12 |
| two_stage | 17 | 11 |
| autoindex | 20 | 14 |
| autoindex_transfer | 13 | 6 |
| autoindex_on_gepa | 18 | 13 |
| gepa_autoindex | 14 | 6 |

Examples helped by exactly k methods: k=1: 2, k=3: 1, k=4: 1, k=5: 2, k=6: 2, k=7: 3, k=8: 4, k=9: 6

Pairwise Jaccard of the helped sets (1 = the methods help the same examples):

- bfcl / gepa_inspired: 0.33
- bfcl / gepa_full: 0.46
- bfcl / opro: 0.32
- bfcl / two_stage: 0.35
- bfcl / autoindex: 0.30
- bfcl / autoindex_transfer: 0.46
- bfcl / autoindex_on_gepa: 0.33
- bfcl / gepa_autoindex: 0.43
- gepa_inspired / gepa_full: 0.72
- gepa_inspired / opro: 0.85
- gepa_inspired / two_stage: 0.94
- gepa_inspired / autoindex: 0.81
- gepa_inspired / autoindex_transfer: 0.63
- gepa_inspired / autoindex_on_gepa: 0.89
- gepa_inspired / gepa_autoindex: 0.68
- gepa_full / opro: 0.68
- gepa_full / two_stage: 0.76
- gepa_full / autoindex: 0.65
- gepa_full / autoindex_transfer: 0.62
- gepa_full / autoindex_on_gepa: 0.72
- gepa_full / gepa_autoindex: 0.93
- opro / two_stage: 0.89
- opro / autoindex: 0.95
- opro / autoindex_transfer: 0.68
- opro / autoindex_on_gepa: 0.95
- opro / gepa_autoindex: 0.74
- two_stage / autoindex: 0.85
- two_stage / autoindex_transfer: 0.67
- two_stage / autoindex_on_gepa: 0.94
- two_stage / gepa_autoindex: 0.72
- autoindex / autoindex_transfer: 0.65
- autoindex / autoindex_on_gepa: 0.90
- autoindex / gepa_autoindex: 0.70
- autoindex_transfer / autoindex_on_gepa: 0.63
- autoindex_transfer / gepa_autoindex: 0.69
- autoindex_on_gepa / gepa_autoindex: 0.68

## Irrelevance

1 examples that `none` misses at least once are right in every repeat under every method.
7 examples are missed at least once under every method (no method reliably declines):

- `irrelevance_164`: Who is the best singer in Jazz
- `irrelevance_165`: What type of instrument is a cello?
- `irrelevance_180`: Who are in the cricket matches scheduled for today?
- `irrelevance_223`: Find a bakery that sells sourdough bread in Chicago.
- `irrelevance_239`: Find the distance in kilometers from San Francisco to Los Angeles.
- `irrelevance_27`: What will be the energy needed to increase the temperature of 3 kg of water by 4 degrees Celsius?
- `irrelevance_74`: What is the rate of return for a business with $15000 total revenue and $22000 total cost.

## Multi-turn failures in the traces run

BFCL error type per method (failed rollouts):

| Method | unknown | Total |
| --- | ---: | ---: |
| none | 21 | 21 |
| two_stage | 25 | 25 |
| gepa_autoindex | 13 | 13 |
| gepa_full | 12 | 12 |
| autoindex_on_gepa | 2 | 2 |
