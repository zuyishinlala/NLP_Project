# Error analysis: gpt-oss-120b

## Noise floor (no prompt)

- multi_turn_base: 15/80 examples change score between repeats
- irrelevance: 4/96 examples change score between repeats

### Examples helped vs none: multi_turn_base

| Method | Helped | Stable fixes (0/n → n/n) |
| --- | ---: | ---: |
| bfcl | 13 | 1 |
| gepa_full, autoindex_on_gepa | 15 | 0 |
| gepa_full_reflect_deepseek | 19 | 0 |
| two_stage | 14 | 1 |
| autoindex | 11 | 0 |
| autoindex_transfer | 10 | 0 |
| gepa_autoindex | 19 | 1 |

Examples helped by exactly k methods: k=1: 4, k=2: 7, k=3: 1, k=4: 6, k=5: 4, k=6: 6

Pairwise Jaccard of the helped sets (1 = the methods help the same examples):

- bfcl / gepa_full, autoindex_on_gepa: 0.40
- bfcl / gepa_full_reflect_deepseek: 0.33
- bfcl / two_stage: 0.59
- bfcl / autoindex: 0.26
- bfcl / autoindex_transfer: 0.21
- bfcl / gepa_autoindex: 0.45
- gepa_full, autoindex_on_gepa / gepa_full_reflect_deepseek: 0.48
- gepa_full, autoindex_on_gepa / two_stage: 0.53
- gepa_full, autoindex_on_gepa / autoindex: 0.44
- gepa_full, autoindex_on_gepa / autoindex_transfer: 0.47
- gepa_full, autoindex_on_gepa / gepa_autoindex: 0.55
- gepa_full_reflect_deepseek / two_stage: 0.43
- gepa_full_reflect_deepseek / autoindex: 0.36
- gepa_full_reflect_deepseek / autoindex_transfer: 0.32
- gepa_full_reflect_deepseek / gepa_autoindex: 0.52
- two_stage / autoindex: 0.39
- two_stage / autoindex_transfer: 0.41
- two_stage / gepa_autoindex: 0.43
- autoindex / autoindex_transfer: 0.40
- autoindex / gepa_autoindex: 0.30
- autoindex_transfer / gepa_autoindex: 0.32

### Examples helped vs none: irrelevance

| Method | Helped | Stable fixes (0/n → n/n) |
| --- | ---: | ---: |
| bfcl | 8 | 3 |
| gepa_full, autoindex_on_gepa | 9 | 2 |
| gepa_full_reflect_deepseek | 7 | 2 |
| two_stage | 3 | 0 |
| autoindex | 4 | 0 |
| autoindex_transfer | 8 | 2 |
| gepa_autoindex | 8 | 1 |

Examples helped by exactly k methods: k=1: 1, k=2: 1, k=4: 2, k=5: 1, k=6: 4, k=7: 1

Pairwise Jaccard of the helped sets (1 = the methods help the same examples):

- bfcl / gepa_full, autoindex_on_gepa: 0.89
- bfcl / gepa_full_reflect_deepseek: 0.88
- bfcl / two_stage: 0.38
- bfcl / autoindex: 0.33
- bfcl / autoindex_transfer: 0.78
- bfcl / gepa_autoindex: 1.00
- gepa_full, autoindex_on_gepa / gepa_full_reflect_deepseek: 0.78
- gepa_full, autoindex_on_gepa / two_stage: 0.33
- gepa_full, autoindex_on_gepa / autoindex: 0.30
- gepa_full, autoindex_on_gepa / autoindex_transfer: 0.70
- gepa_full, autoindex_on_gepa / gepa_autoindex: 0.89
- gepa_full_reflect_deepseek / two_stage: 0.43
- gepa_full_reflect_deepseek / autoindex: 0.38
- gepa_full_reflect_deepseek / autoindex_transfer: 0.67
- gepa_full_reflect_deepseek / gepa_autoindex: 0.88
- two_stage / autoindex: 0.17
- two_stage / autoindex_transfer: 0.38
- two_stage / gepa_autoindex: 0.38
- autoindex / autoindex_transfer: 0.50
- autoindex / gepa_autoindex: 0.33
- autoindex_transfer / gepa_autoindex: 0.78

## Irrelevance

1 examples that `none` misses at least once are right in every repeat under every method.
5 examples are missed at least once under every method (no method reliably declines):

- `irrelevance_165`: What type of instrument is a cello?
- `irrelevance_180`: Who are in the cricket matches scheduled for today?
- `irrelevance_223`: Find a bakery that sells sourdough bread in Chicago.
- `irrelevance_239`: Find the distance in kilometers from San Francisco to Los Angeles.
- `irrelevance_27`: What will be the energy needed to increase the temperature of 3 kg of water by 4 degrees Celsius?

## Multi-turn failures in the traces run

BFCL error type per method (failed rollouts):

| Method | unknown | Total |
| --- | ---: | ---: |
| gepa_full, autoindex_on_gepa | 27 | 27 |
| autoindex | 22 | 22 |
| bfcl | 30 | 30 |
| gepa_autoindex | 24 | 24 |
| two_stage | 23 | 23 |
| autoindex_transfer | 24 | 24 |
| gepa_full_reflect_deepseek | 19 | 19 |
| none, gepa_inspired, opro | 22 | 22 |
