Split: heldout. Complete blocks (same task and repetition in every arm): 18; tasks: 6. Rows recorded: 54, used: 54. Incomplete blocks, left out: none

| measure | Native OpenClaw (None) | Previous TaskRail (b1c6f64) | Optimized TaskRail (ab96bbb) |
|---|---:|---:|---:|
| runs | 18 | 18 | 18 |
| failed starts / infrastructure errors | 0 | 0 | 0 |
| verified successes (hidden check) | 14 | 15 | 15 |
| visible check passed | 18 | 18 | 18 |
| quality (mean, 0 to 1) | 0.861 | 0.889 | 0.917 |
| said done, hidden check failed | 4 | 3 | 2 |
| model calls | 263 | 423 | 281 |
| worker sessions | 9 | 21 | 19 |
| fresh input | 789 | 1,269 | 843 |
| cache reads | 3,992,435 | 6,572,280 | 4,399,714 |
| cache writes | 390,195 | 493,399 | 363,112 |
| output (reasoning included) | 63,654 | 99,497 | 62,678 |
| of which reasoning | 6,914 | 9,226 | 6,189 |
| total tokens | 4,447,073 | 7,166,445 | 4,826,347 |
| calls without usage report | 0 | 0 | 0 |
| USD (list prices) | 2.0128 | 2.8882 | 1.9762 |
| USD, sensitivity: first call of every session without cache reads | 2.5277 | 3.5704 | 2.643 |
| USD per verified success | 0.1438 | 0.1925 | 0.1317 |
| tokens per verified success | 317,648 | 477,763 | 321,756 |
| median seconds per run | 68.7 | 107.4 | 75.75 |
| human actions during the run | 0 | 0 | 0 |
| worker tokens, TaskRail's own count | 0 | 3,944,309 | 3,901,138 |
| worker tokens, relay count | 1,910,643 | 3,944,309 | 4,041,794 |

USD by role: A: chat $1.0497 (170 calls), worker $0.8807 (78 calls), correction_chat $0.0824 (15 calls), correction_worker $0.0000 (0 calls); B: chat $1.1186 (199 calls), worker $1.5175 (191 calls), correction_chat $0.0710 (15 calls), correction_worker $0.1813 (18 calls); C: chat $0.3755 (74 calls), worker $1.3836 (174 calls), correction_chat $0.0150 (3 calls), correction_worker $0.2021 (30 calls)

| pair | n | measure | mean difference (95% interval) | ratio (95% interval) |
|---|---:|---|---:|---:|
| B-A | 18 | usd | 0.0486 (0.0108 to 0.0763) | 1.435 (1.051 to 2.371) |
| B-A | 18 | usd_cold | 0.0579 (-0.0 to 0.0945) | 1.413 (1.0 to 2.34) |
| B-A | 18 | tokens | 151076.2222 (122160.1111 to 179992.3333) | 1.611 (1.303 to 2.286) |
| B-A | 18 | calls | 8.8889 (7.3889 to 10.3333) | 1.608 (1.372 to 1.922) |
| B-A | 18 | wall_s | 40.1389 (28.75 to 57.9444) | 1.56 (1.449 to 1.681) |
| B-A | 18 | hidden_pass | 0.0556 (0.0 to 0.1667) |  |
| B-A | 18 | quality | 0.0278 (-0.0833 to 0.1667) |  |
| C-A | 18 | usd | -0.002 (-0.0681 to 0.0374) | 0.982 (0.686 to 1.759) |
| C-A | 18 | usd_cold | 0.0064 (-0.0845 to 0.0588) | 1.046 (0.692 to 1.912) |
| C-A | 18 | tokens | 21070.7778 (-87239.2778 to 94691.3889) | 1.085 (0.805 to 1.674) |
| C-A | 18 | calls | 1 (-4.3889 to 4.1111) | 1.068 (0.803 to 1.395) |
| C-A | 18 | wall_s | 4.9944 (-1.0556 to 11.1611) | 1.07 (0.987 to 1.19) |
| C-A | 18 | hidden_pass | 0.0556 (0.0 to 0.1667) |  |
| C-A | 18 | quality | 0.0556 (0.0 to 0.1667) |  |
| C-B | 18 | usd | -0.0507 (-0.0842 to -0.0228) | 0.684 (0.613 to 0.791) |
| C-B | 18 | usd_cold | -0.0515 (-0.089 to -0.0226) | 0.74 (0.674 to 0.845) |
| C-B | 18 | tokens | -130005.4444 (-234874.0556 to -56307.0556) | 0.673 (0.582 to 0.808) |
| C-B | 18 | calls | -7.8889 (-13.1667 to -4.3333) | 0.664 (0.578 to 0.76) |
| C-B | 18 | wall_s | -35.1444 (-57.9944 to -18.35) | 0.686 (0.606 to 0.796) |
| C-B | 18 | hidden_pass | 0.0 (0.0 to 0.0) |  |
| C-B | 18 | quality | 0.0278 (0.0 to 0.0833) |  |

| task | kind | split | A ok, USD, calls | B ok, USD, calls | C ok, USD, calls |
|---|---|---|---:|---:|---:|
| hours | data | heldout | 3/3, 0.1265, 25 | 3/3, 0.2909, 52 | 3/3, 0.2617, 38 |
| latefee | correction | heldout | 3/3, 0.2137, 39 | 3/3, 0.3981, 63 | 3/3, 0.3146, 51 |
| release | multi_file | heldout | 3/3, 0.2563, 37 | 3/3, 0.5231, 70 | 3/3, 0.2872, 45 |
| slug | simple | heldout | 3/3, 0.0442, 21 | 3/3, 0.1726, 38 | 3/3, 0.1001, 28 |
| stack | docs | heldout | 2/3, 0.2396, 40 | 3/3, 0.4856, 74 | 3/3, 0.3626, 54 |
| two_ledger | workers | heldout | 0/3, 1.1324, 101 | 0/3, 1.0178, 126 | 0/3, 0.6501, 65 |

Intervals: bootstrap over tasks (all repetitions of a task together), 4,000 draws, fixed seed; they hold for these tasks only. An interval that includes zero (ratio: one) shows no difference; it does not show that the arms are equal. Correction = calls after the first failed check once work had begun (heuristic).
