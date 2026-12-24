Split: heldout. Complete blocks (same task and repetition in every arm): 18; tasks: 6. Rows recorded: 72, used: 72. Incomplete blocks, left out: none

| measure | Native OpenClaw (None) | Optimized TaskRail (ab96bbb) | Optimized TaskRail, small worker model (ab96bbb) | Native OpenClaw, small model (None) |
|---|---:|---:|---:|---:|
| runs | 18 | 18 | 18 | 18 |
| failed starts / infrastructure errors | 0 | 0 | 0 | 0 |
| verified successes (hidden check) | 14 | 15 | 14 | 10 |
| visible check passed | 18 | 18 | 18 | 18 |
| quality (mean, 0 to 1) | 0.861 | 0.917 | 0.806 | 0.611 |
| said done, hidden check failed | 4 | 2 | 3 | 8 |
| model calls | 263 | 281 | 251 | 279 |
| worker sessions | 9 | 19 | 18 | 8 |
| fresh input | 789 | 843 | 753 | 837 |
| cache reads | 3,992,435 | 4,399,714 | 4,621,539 | 5,515,443 |
| cache writes | 390,195 | 363,112 | 464,707 | 524,057 |
| output (reasoning included) | 63,654 | 62,678 | 102,283 | 120,038 |
| of which reasoning | 6,914 | 6,189 | 44,356 | 57,174 |
| total tokens | 4,447,073 | 4,826,347 | 5,189,282 | 6,160,375 |
| calls without usage report | 0 | 0 | 0 | 0 |
| USD (list prices) | 2.0128 | 1.9762 | 0.521 | 0.1808 |
| USD, sensitivity: first call of every session without cache reads | 2.5277 | 2.643 | 0.8497 | 0.2065 |
| USD per verified success | 0.1438 | 0.1317 | 0.0372 | 0.0181 |
| tokens per verified success | 317,648 | 321,756 | 370,663 | 616,038 |
| median seconds per run | 68.7 | 75.75 | 78.5 | 76.65 |
| human actions during the run | 0 | 0 | 0 | 0 |
| worker tokens, TaskRail's own count | 0 | 3,901,138 | 4,405,354 | 0 |
| worker tokens, relay count | 1,910,643 | 4,041,794 | 4,405,354 | 2,806,318 |

USD by role: A: chat $1.0497 (170 calls), worker $0.8807 (78 calls), correction_chat $0.0824 (15 calls), correction_worker $0.0000 (0 calls); C: chat $0.3755 (74 calls), worker $1.3836 (174 calls), correction_chat $0.0150 (3 calls), correction_worker $0.2021 (30 calls); D: chat $0.3597 (71 calls), worker $0.1182 (154 calls), correction_chat $0.0287 (6 calls), correction_worker $0.0144 (20 calls); E: chat $0.0933 (183 calls), worker $0.0804 (82 calls), correction_chat $0.0071 (14 calls), correction_worker $0.0000 (0 calls)

| pair | n | measure | mean difference (95% interval) | ratio (95% interval) |
|---|---:|---|---:|---:|
| C-A | 18 | usd | -0.002 (-0.0681 to 0.0374) | 0.982 (0.686 to 1.759) |
| C-A | 18 | usd_cold | 0.0064 (-0.0845 to 0.0588) | 1.046 (0.692 to 1.912) |
| C-A | 18 | tokens | 21070.7778 (-87239.2778 to 94691.3889) | 1.085 (0.805 to 1.674) |
| C-A | 18 | calls | 1 (-4.3889 to 4.1111) | 1.068 (0.803 to 1.395) |
| C-A | 18 | wall_s | 4.9944 (-1.0556 to 11.1611) | 1.07 (0.987 to 1.19) |
| C-A | 18 | hidden_pass | 0.0556 (0.0 to 0.1667) |  |
| C-A | 18 | quality | 0.0556 (0.0 to 0.1667) |  |
| D-A | 18 | usd | -0.0829 (-0.187 to -0.0184) | 0.259 (0.152 to 0.546) |
| D-A | 18 | usd_cold | -0.0932 (-0.2235 to -0.0155) | 0.336 (0.189 to 0.724) |
| D-A | 18 | tokens | 41233.8333 (19395.1667 to 61668.5556) | 1.167 (1.045 to 1.464) |
| D-A | 18 | calls | -0.6667 (-6.4444 to 3.2222) | 0.954 (0.707 to 1.289) |
| D-A | 18 | wall_s | 7.3111 (0.0611 to 14.9833) | 1.102 (1.001 to 1.187) |
| D-A | 18 | hidden_pass | 0.0 (-0.2222 to 0.2222) |  |
| D-A | 18 | quality | -0.0556 (-0.2222 to 0.1111) |  |
| E-A | 18 | usd | -0.1018 (-0.2027 to -0.0385) | 0.09 (0.078 to 0.095) |
| E-A | 18 | usd_cold | -0.129 (-0.2547 to -0.053) | 0.082 (0.07 to 0.086) |
| E-A | 18 | tokens | 95183.4444 (9695.1667 to 236240.1111) | 1.385 (1.081 to 1.509) |
| E-A | 18 | calls | 0.8889 (-0.6111 to 2.7778) | 1.061 (0.936 to 1.121) |
| E-A | 18 | wall_s | 14.5556 (-3.5333 to 37.8111) | 1.203 (0.951 to 1.451) |
| E-A | 18 | hidden_pass | -0.2222 (-0.5 to 0.0556) |  |
| E-A | 18 | quality | -0.25 (-0.5 to 0.0) |  |
| D-C | 18 | usd | -0.0808 (-0.1223 to -0.0469) | 0.264 (0.214 to 0.354) |
| D-C | 18 | usd_cold | -0.0996 (-0.1431 to -0.0635) | 0.322 (0.265 to 0.409) |
| D-C | 18 | tokens | 20163.0556 (-49934.1667 to 115620.6111) | 1.075 (0.792 to 1.324) |
| D-C | 18 | calls | -1.6667 (-3.1111 to 0.2778) | 0.893 (0.794 to 1.02) |
| D-C | 18 | wall_s | 2.3167 (-5.3722 to 12.1944) | 1.03 (0.912 to 1.136) |
| D-C | 18 | hidden_pass | -0.0556 (-0.2222 to 0.1111) |  |
| D-C | 18 | quality | -0.1111 (-0.2222 to 0.0) |  |
| E-C | 18 | usd | -0.0997 (-0.1384 to -0.0658) | 0.091 (0.051 to 0.134) |
| E-C | 18 | usd_cold | -0.1354 (-0.1746 to -0.1013) | 0.078 (0.041 to 0.121) |
| E-C | 18 | tokens | 74112.6667 (-56303.1667 to 315034.7222) | 1.276 (0.72 to 1.862) |
| E-C | 18 | calls | -0.1111 (-4.1111 to 6.9444) | 0.993 (0.683 to 1.386) |
| E-C | 18 | wall_s | 9.5611 (-9.1389 to 35.6944) | 1.125 (0.869 to 1.412) |
| E-C | 18 | hidden_pass | -0.2778 (-0.6111 to 0.0556) |  |
| E-C | 18 | quality | -0.3056 (-0.6389 to 0.0) |  |
| E-D | 18 | usd | -0.0189 (-0.025 to -0.0127) | 0.347 (0.154 to 0.608) |
| E-D | 18 | usd_cold | -0.0357 (-0.0426 to -0.0285) | 0.243 (0.104 to 0.445) |
| E-D | 18 | tokens | 53949.6111 (-38341.5556 to 208774.9444) | 1.187 (0.776 to 1.438) |
| E-D | 18 | calls | 1.5556 (-3 to 8.8889) | 1.112 (0.77 to 1.567) |
| E-D | 18 | wall_s | 7.2444 (-7.25 to 25.0111) | 1.092 (0.896 to 1.261) |
| E-D | 18 | hidden_pass | -0.2222 (-0.5556 to 0.0) |  |
| E-D | 18 | quality | -0.1944 (-0.5278 to 0.0556) |  |

| task | kind | split | A ok, USD, calls | C ok, USD, calls | D ok, USD, calls | E ok, USD, calls |
|---|---|---|---:|---:|---:|---:|
| hours | data | heldout | 3/3, 0.1265, 25 | 3/3, 0.2617, 38 | 3/3, 0.0731, 28 | 3/3, 0.0140, 25 |
| latefee | correction | heldout | 3/3, 0.2137, 39 | 3/3, 0.3146, 51 | 2/3, 0.0626, 40 | 1/3, 0.0185, 41 |
| release | multi_file | heldout | 3/3, 0.2563, 37 | 3/3, 0.2872, 45 | 2/3, 0.1134, 54 | 2/3, 0.0184, 40 |
| slug | simple | heldout | 3/3, 0.0442, 21 | 3/3, 0.1001, 28 | 3/3, 0.0498, 24 | 3/3, 0.0023, 15 |
| stack | docs | heldout | 2/3, 0.2396, 40 | 3/3, 0.3626, 54 | 3/3, 0.0959, 46 | 0/3, 0.0225, 42 |
| two_ledger | workers | heldout | 0/3, 1.1324, 101 | 0/3, 0.6501, 65 | 1/3, 0.1262, 59 | 1/3, 0.1053, 116 |

Intervals: bootstrap over tasks (all repetitions of a task together), 4,000 draws, fixed seed; they hold for these tasks only. An interval that includes zero (ratio: one) shows no difference; it does not show that the arms are equal. Correction = calls after the first failed check once work had begun (heuristic).
