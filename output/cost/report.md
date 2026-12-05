### GLM-5.3

| Method | Search rollouts | Prompt chars | multi_turn_base acc % | multi_turn_base in / out tokens | irrelevance acc % | irrelevance in / out tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| none | 0 | 0 | 78.4 | 55,074 / 2,251 | 76.6 | 270 / 449 |
| bfcl | 0 | 689 | 76.6 | 57,253 / 2,213 | 76.3 | 411 / 421 |
| gepa_inspired | 1360 | 3,422 | 80.0 | 57,083 / 2,216 | 90.4 | 955 / 458 |
| gepa_full | 1384 | 12,815 | 83.8 | 83,827 / 2,628 | 84.4 | 2,873 / 582 |
| opro | 1024 | 3,997 | 75.6 | 61,136 / 2,839 | 91.9 | 1,053 / 677 |
| two_stage | 800 | 2,593 | 73.1 | 58,935 / 2,807 | 90.9 | 776 / 635 |
| autoindex | 272 | 0 | 79.7 | 65,835 / 2,345 | 93.2 | 354 / 516 |
| autoindex_transfer | 0 | 0 | 79.4 | 63,863 / 2,338 | 85.4 | 307 / 572 |
| autoindex_on_gepa | 512 (+1384 prompt) | 12,815 | 85.0 | 107,873 / 2,533 | 91.9 | 2,951 / 502 |
| gepa_autoindex | 1372 | 4,853 | 85.0 | 60,633 / 2,381 | 87.0 | 1,231 / 502 |

### DeepSeek-V4.1-Flash

| Method | Search rollouts | Prompt chars | multi_turn_base acc % | multi_turn_base in / out tokens | irrelevance acc % | irrelevance in / out tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| none | 0 | 0 | 65.9 | 62,072 / 1,778 | 77.9 | 405 / 476 |
| bfcl | 0 | 689 | 68.4 | 61,802 / 1,582 | 88.5 | 546 / 250 |
| gepa_inspired | 888 | 4,101 | 81.2 | 79,778 / 1,863 | 92.4 | 1,203 / 297 |
| gepa_full | 1312 | 8,599 | 80.0 | 87,252 / 1,926 | 94.3 | 2,116 / 307 |
| opro | 1024 | 2,839 | 75.9 | 63,648 / 1,493 | 94.0 | 933 / 280 |
| two_stage | 792 | 3,728 | 83.8 | 66,470 / 1,596 | 93.5 | 1,115 / 384 |
| autoindex | 528 | 0 | 68.4 | 69,854 / 1,814 | 87.0 | 442 / 358 |
| autoindex_transfer | 0 | 0 | 65.6 | 63,549 / 1,757 | 80.2 | 405 / 414 |
| autoindex_on_two_stage | 632 (+792 prompt) | 3,728 | 83.8 | 66,470 / 1,596 | 93.5 | 1,115 / 384 |
| autoindex_on_gepa | 408 (+1312 prompt) | 8,599 | 79.4 | 101,974 / 1,940 | 95.8 | 2,177 / 264 |
| gepa_autoindex | 1320 | 3,683 | 78.4 | 104,541 / 1,674 | 95.1 | 1,244 / 274 |

### gpt-oss-120b

| Method | Search rollouts | Prompt chars | multi_turn_base acc % | multi_turn_base in / out tokens | irrelevance acc % | irrelevance in / out tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| none | 0 | 0 | 68.4 | 36,123 / 886 | 89.1 | 201 / 777 |
| bfcl | 0 | 689 | 65.9 | 38,139 / 920 | 92.7 | 343 / 188 |
| gepa_inspired | 760 | 0 | 68.4 | 36,123 / 886 | 89.1 | 201 / 777 |
| gepa_full | 1408 | 6,609 | 67.8 | 53,633 / 1,186 | 93.8 | 1,647 / 270 |
| gepa_full_reflect_deepseek | 1328 | 9,097 | 69.7 | 58,187 / 998 | 93.0 | 1,988 / 283 |
| opro | 1024 | 0 | 68.4 | 36,123 / 886 | 89.1 | 201 / 777 |
| two_stage | 936 | 1,989 | 69.4 | 40,383 / 1,020 | 84.6 | 593 / 365 |
| autoindex | 392 | 0 | 69.7 | 38,188 / 925 | 90.4 | 202 / 775 |
| autoindex_transfer | 0 | 0 | 67.5 | 46,195 / 939 | 94.0 | 239 / 815 |
| autoindex_on_gepa | 232 (+1408 prompt) | 6,609 | 67.8 | 53,633 / 1,186 | 93.8 | 1,647 / 270 |
| gepa_autoindex | 1301 | 6,896 | 71.6 | 54,619 / 1,035 | 92.7 | 1,779 / 318 |
