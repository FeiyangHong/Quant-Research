# M13 验证范围

2026-12-02实际执行：

| 检查 | 结果 |
|---|---|
| `python -m pytest tests/test_m13_lowvol.py review_code/m13/test_independent.py -q` | 8 passed；无新增跳过 |
| `python -m pytest -q -rs tests review_code` | 1276 passed, 10 skipped, 1 warning；247.53秒 |
| `python review_code/m13/verify_results.py --results runs/m13_lowvol_v1` | PASS；全逐股网格及原始价格固定案例，非作者本地真实复算 |
| `python review_code/m13/public_check.py --results reports/m13_lowvol` | PASS_PUBLIC_AGGREGATE_ARITHMETIC；两期区间/组均值/公开原字节hash；不认证私有来源 |
| `python review_code/m13/coverage.py --results reports/m13_lowvol` | 108月依赖：71有效、27决策源缺口、8标签源缺口、2期末删失；原统计不改 |

本地完整测试的10个跳过均为既有档案依赖：M5真实账户构建日历1项、原财报PDF6项、原市值来源1项；M6旧采集事故账本1项、175个旧原件依赖1项。可移植机制测试仍运行，不能把这些skip改称真实来源PASS。唯一warning来自M4旧测试的pandas空/全NA拼接FutureWarning；未扩展本轮范围去改旧模块。

复核和生产作者不同，独立区间使用旧非作者标量算法；两个区间是原预登记端点的复算，不是新增检验网格。固定五类价格案例按代码/月排序，未用收益挑样本。核对范围和最大误差见INDEPENDENT_RECOMPUTATION.json；不把agent审查当human。

公开CI运行相同完整pytest，并新增公共聚合核验命令。它不含私有逐股表、SQLite或未公开旧原件，因此真实源核验范围与本地不同。**本文件冻结时最终交付HEAD CI尚待运行**；最终SHA、workflow/job、通过数和skip以[PR #6交付回执](https://github.com/FeiyangHong/Quant-Research/pull/6)为准，不沿用旧HEAD绿灯。完成后不自动合并。
