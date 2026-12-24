Split: tuning. Complete blocks (same task and repetition in every arm): 6; tasks: 6. Rows recorded: 30, used: 30. Incomplete blocks, left out: none Tasks left out by option: lanes36

| measure | Native OpenClaw (None) | Previous TaskRail (b1c6f64) | Optimized TaskRail (32dfdb7) | Optimized TaskRail, small worker model (32dfdb7) | Native OpenClaw, small model (None) |
|---|---:|---:|---:|---:|---:|
| runs | 6 | 6 | 6 | 6 | 6 |
| failed starts / infrastructure errors | 0 | 0 | 0 | 0 | 1 |
| verified successes (hidden check) | 6 | 6 | 5 | 4 | 5 |
| visible check passed | 6 | 6 | 6 | 6 | 6 |
| quality (mean, 0 to 1) | 1.0 | 1.0 | 0.833 | 0.667 | 0.833 |
| said done, hidden check failed | 0 | 0 | 0 | 1 | 1 |
| model calls | 63 | 128 | 98 | 97 | 67 |
| worker sessions | 3 | 7 | 9 | 10 | 3 |
| fresh input | 189 | 384 | 294 | 291 | 201 |
| cache reads | 815,897 | 1,668,086 | 1,090,568 | 1,157,031 | 699,437 |
| cache writes | 54,803 | 114,691 | 94,330 | 112,782 | 58,643 |
| output (reasoning included) | 10,598 | 24,423 | 15,494 | 31,177 | 20,686 |
| of which reasoning | 981 | 967 | 950 | 14,483 | 9,212 |
| total tokens | 881,487 | 1,807,584 | 1,200,686 | 1,301,281 | 778,967 |
| calls without usage report | 0 | 0 | 0 | 0 | 0 |
| USD (list prices) | 0.325 | 0.6985 | 0.5004 | 0.152 | 0.0247 |
| USD, sensitivity: first call of every session without cache reads | 0.4891 | 0.938 | 0.7595 | 0.2709 | 0.0314 |
| USD per verified success | 0.0542 | 0.1164 | 0.1001 | 0.038 | 0.0049 |
| tokens per verified success | 146,914 | 301,264 | 240,137 | 325,320 | 155,793 |
| median seconds per run | 41.65 | 76.55 | 58.2 | 56.45 | 46.95 |
| human actions during the run | 0 | 0 | 0 | 0 | 0 |
| worker tokens, TaskRail's own count | 0 | 826,109 | 900,633 | 1,031,678 | 0 |
| worker tokens, relay count | 88,461 | 826,109 | 900,633 | 1,031,678 | 258,416 |

USD by role: A: chat $0.2752 (52 calls), worker $0.0498 (11 calls), correction_chat $0.0000 (0 calls), correction_worker $0.0000 (0 calls); B: chat $0.3380 (65 calls), worker $0.3149 (52 calls), correction_chat $0.0215 (4 calls), correction_worker $0.0241 (7 calls); C: chat $0.1135 (22 calls), worker $0.2288 (46 calls), correction_chat $0.0373 (7 calls), correction_worker $0.1208 (23 calls); D: chat $0.0997 (23 calls), worker $0.0204 (43 calls), correction_chat $0.0182 (4 calls), correction_worker $0.0137 (27 calls); E: chat $0.0134 (37 calls), worker $0.0078 (22 calls), correction_chat $0.0035 (8 calls), correction_worker $0.0000 (0 calls)

| pair | n | measure | mean difference (95% interval) | ratio (95% interval) |
|---|---:|---|---:|---:|
| B-A | 6 | usd | 0.0623 (0.0515 to 0.0772) | 2.15 (1.888 to 2.727) |
| B-A | 6 | usd_cold | 0.0748 (0.0585 to 0.0925) | 1.918 (1.577 to 2.435) |
| B-A | 6 | tokens | 154349.5 (128692.6667 to 179908.1667) | 2.051 (1.748 to 2.674) |
| B-A | 6 | calls | 10.8333 (9 to 12.5) | 2.032 (1.895 to 2.228) |
| B-A | 6 | wall_s | 38.0833 (26.55 to 51.5167) | 1.949 (1.699 to 2.196) |
| B-A | 6 | hidden_pass | 0.0 (0.0 to 0.0) |  |
| B-A | 6 | quality | 0.0 (0.0 to 0.0) |  |
| C-A | 6 | usd | 0.0292 (0.0115 to 0.0482) | 1.54 (1.323 to 1.716) |
| C-A | 6 | usd_cold | 0.0451 (0.0279 to 0.0697) | 1.553 (1.351 to 1.841) |
| C-A | 6 | tokens | 53199.8333 (2967.5 to 110582.8333) | 1.362 (1.024 to 1.84) |
| C-A | 6 | calls | 5.8333 (2 to 9.8333) | 1.556 (1.222 to 1.821) |
| C-A | 6 | wall_s | 17.8167 (3.9 to 33.8833) | 1.444 (1.115 to 1.809) |
| C-A | 6 | hidden_pass | -0.1667 (-0.5 to 0.0) |  |
| C-A | 6 | quality | -0.1667 (-0.5 to 0.0) |  |
| D-A | 6 | usd | -0.0288 (-0.0481 to -0.009) | 0.468 (0.353 to 0.731) |
| D-A | 6 | usd_cold | -0.0364 (-0.0671 to -0.0093) | 0.554 (0.399 to 0.829) |
| D-A | 6 | tokens | 69965.6667 (6545.5 to 144787.8333) | 1.476 (1.062 to 1.742) |
| D-A | 6 | calls | 5.6667 (-1 to 13.5) | 1.54 (0.91 to 2.27) |
| D-A | 6 | wall_s | 28.8 (7.7667 to 58.35) | 1.718 (1.202 to 2.31) |
| D-A | 6 | hidden_pass | -0.3333 (-0.6667 to 0.0) |  |
| D-A | 6 | quality | -0.3333 (-0.6667 to 0.0) |  |
| E-A | 6 | usd | -0.05 (-0.0719 to -0.0288) | 0.076 (0.052 to 0.114) |
| E-A | 6 | usd_cold | -0.0763 (-0.1047 to -0.0495) | 0.064 (0.047 to 0.084) |
| E-A | 6 | tokens | -17086.6667 (-91931.6667 to 87478.3333) | 0.884 (0.513 to 1.681) |
| E-A | 6 | calls | 0.6667 (-3 to 6.3333) | 1.063 (0.648 to 1.513) |
| E-A | 6 | wall_s | 83.35 (-3.6667 to 244.9167) | 3.077 (0.902 to 6.783) |
| E-A | 6 | hidden_pass | -0.1667 (-0.5 to 0.0) |  |
| E-A | 6 | quality | -0.1667 (-0.5 to 0.0) |  |
| C-B | 6 | usd | -0.033 (-0.0518 to -0.0131) | 0.716 (0.5 to 0.897) |
| C-B | 6 | usd_cold | -0.0297 (-0.0516 to -0.0053) | 0.81 (0.646 to 0.966) |
| C-B | 6 | tokens | -101149.6667 (-152230.5 to -51434.8333) | 0.664 (0.456 to 0.83) |
| C-B | 6 | calls | -5 (-8.5 to -2.1667) | 0.766 (0.563 to 0.915) |
| C-B | 6 | wall_s | -20.2667 (-28.0667 to -11.9) | 0.741 (0.608 to 0.858) |
| C-B | 6 | hidden_pass | -0.1667 (-0.5 to 0.0) |  |
| C-B | 6 | quality | -0.1667 (-0.5 to 0.0) |  |
| D-B | 6 | usd | -0.0911 (-0.1217 to -0.0627) | 0.218 (0.187 to 0.264) |
| D-B | 6 | usd_cold | -0.1112 (-0.1413 to -0.081) | 0.289 (0.25 to 0.344) |
| D-B | 6 | tokens | -84383.8333 (-150262.5 to -19190.6667) | 0.72 (0.43 to 0.947) |
| D-B | 6 | calls | -5.1667 (-11.3333 to 1.8333) | 0.758 (0.481 to 1.081) |
| D-B | 6 | wall_s | -9.2833 (-28.7833 to 10.3) | 0.881 (0.62 to 1.12) |
| D-B | 6 | hidden_pass | -0.3333 (-0.6667 to 0.0) |  |
| D-B | 6 | quality | -0.3333 (-0.6667 to 0.0) |  |
| E-B | 6 | usd | -0.1123 (-0.1469 to -0.0815) | 0.035 (0.021 to 0.058) |
| E-B | 6 | usd_cold | -0.1511 (-0.187 to -0.1189) | 0.033 (0.021 to 0.054) |
| E-B | 6 | tokens | -171436.1667 (-256481 to -81285) | 0.431 (0.237 to 0.722) |
| E-B | 6 | calls | -10.1667 (-14.1667 to -4.6667) | 0.523 (0.303 to 0.794) |
| E-B | 6 | wall_s | 45.2667 (-44.2333 to 211.05) | 1.579 (0.472 to 3.919) |
| E-B | 6 | hidden_pass | -0.1667 (-0.5 to 0.0) |  |
| E-B | 6 | quality | -0.1667 (-0.5 to 0.0) |  |
| D-C | 6 | usd | -0.0581 (-0.0959 to -0.0216) | 0.304 (0.21 to 0.532) |
| D-C | 6 | usd_cold | -0.0814 (-0.1258 to -0.0389) | 0.357 (0.265 to 0.531) |
| D-C | 6 | tokens | 16765.8333 (-84970.5 to 124897.5) | 1.084 (0.578 to 1.666) |
| D-C | 6 | calls | -0.1667 (-6.6667 to 6.3333) | 0.99 (0.622 to 1.408) |
| D-C | 6 | wall_s | 10.9833 (-13.95 to 36.5333) | 1.19 (0.77 to 1.644) |
| D-C | 6 | hidden_pass | -0.1667 (-0.5 to 0.0) |  |
| D-C | 6 | quality | -0.1667 (-0.5 to 0.0) |  |
| E-C | 6 | usd | -0.0793 (-0.1171 to -0.0427) | 0.049 (0.033 to 0.072) |
| E-C | 6 | usd_cold | -0.1214 (-0.1637 to -0.0805) | 0.041 (0.028 to 0.061) |
| E-C | 6 | tokens | -70286.5 (-137089.6667 to -9156.8333) | 0.649 (0.444 to 0.953) |
| E-C | 6 | calls | -5.1667 (-9.5 to -0.3333) | 0.684 (0.494 to 0.981) |
| E-C | 6 | wall_s | 65.5333 (-19.7 to 226.7) | 2.131 (0.709 to 4.879) |
| E-C | 6 | hidden_pass | 0.0 (0.0 to 0.0) |  |
| E-C | 6 | quality | 0.0 (0.0 to 0.0) |  |
| E-D | 6 | usd | -0.0212 (-0.0273 to -0.0159) | 0.162 (0.079 to 0.284) |
| E-D | 6 | usd_cold | -0.0399 (-0.0473 to -0.0335) | 0.116 (0.06 to 0.202) |
| E-D | 6 | tokens | -87052.3333 (-230561 to 68337.3333) | 0.599 (0.295 to 1.561) |
| E-D | 6 | calls | -5 (-15 to 6.5) | 0.691 (0.355 to 1.533) |
| E-D | 6 | wall_s | 54.55 (-47.3667 to 222.75) | 1.791 (0.453 to 4.578) |
| E-D | 6 | hidden_pass | 0.1667 (0.0 to 0.5) |  |
| E-D | 6 | quality | 0.1667 (0.0 to 0.5) |  |

| task | kind | split | A ok, USD, calls | B ok, USD, calls | C ok, USD, calls | D ok, USD, calls | E ok, USD, calls |
|---|---|---|---:|---:|---:|---:|---:|
| average | correction | tuning | 1/1, 0.0815, 11 | 1/1, 0.1431, 22 | 1/1, 0.1467, 21 | 0/1, 0.0240, 18 | 1/1, 0.0044, 11 |
| kv | simple | tuning | 1/1, 0.0165, 7 | 1/1, 0.0600, 14 | 1/1, 0.0234, 8 | 1/1, 0.0169, 8 | 1/1, 0.0011, 5 |
| percent | docs | tuning | 1/1, 0.0921, 13 | 1/1, 0.1889, 27 | 0/1, 0.1264, 26 | 0/1, 0.0392, 37 | 0/1, 0.0049, 13 |
| rename | multi_file | tuning | 1/1, 0.0221, 8 | 1/1, 0.0825, 20 | 1/1, 0.0262, 7 | 1/1, 0.0271, 15 | 1/1, 0.0009, 3 |
| stock | data | tuning | 1/1, 0.0417, 9 | 1/1, 0.0947, 18 | 1/1, 0.0545, 12 | 1/1, 0.0219, 9 | 1/1, 0.0029, 6 |
| two_conf | workers | tuning | 1/1, 0.0710, 15 | 1/1, 0.1294, 27 | 1/1, 0.1232, 24 | 1/1, 0.0229, 10 | 1/1, 0.0105, 29 |

Intervals: bootstrap over tasks (all repetitions of a task together), 4,000 draws, fixed seed; they hold for these tasks only. An interval that includes zero (ratio: one) shows no difference; it does not show that the arms are equal. Correction = calls after the first failed check once work had begun (heuristic).
