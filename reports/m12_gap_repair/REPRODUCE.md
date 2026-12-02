# M12 固定缺口修复与原 F10 复核

本轮只修订数据，研究定义仍为 `configs/m12_continuation.json`（SHA-256 `57992d8532acf51ac2b72adba20f0c60dee9c6c4a354959c9aae2c59ee286879`）。前次结果已观察；本轮不是独立盲测。没有股票账户或新信号。

## 版本与真实输入

生产代码本地提交 `c36ee404b047a0a77b4a380fd3a7fc04ca0575a6`，公开等树提交 `c2664019493e819bd47a7f12d324078d5a052467`，树 `336666ddcb63a7f4030d7668edd47e507f913cf0`。随后在任何新 IC 前冻结最终来源与运行登记：本地 `a6cabf48cf47ebe9a0c2dcff6d78d5023f8cedb8`、公开 `659ee089d41c07c59747ffebedcc78f9086f1f28`，树 `1ebe0508a5e730dc68806590c1e2f31cfbeba376`。实际运行使用后一份本地提交；二者的生产代码相同。公开上传在运行启动后完成，原始本地登记和提交先于运行，不称作所有公开上传均先于运行。

最终源收据 SHA-256：`70237974d86617c12cd679b139662af5a2f743dda24c8adceffa813adb386f13`。必须同时具有其绑定的原始祖先档案、失败记录和实际响应，不能仅凭公开聚合表重建原件。`RUN_REGISTRATION.json`、`PROVENANCE.json`、`SOURCE_EVIDENCE.json` 与 `LOCAL_ARTIFACT_HASHES.json` 分别绑定登记、实际执行、源与完整本地产物。

原初次源验收失败的收据继续保留，旧88字节已扣未归档及未知网络字节不退款、不补造。原三日检查为 FAILED；后续两次同连接成功只证明对应时刻的短期传输能力。有限恢复在原截止前停止，没有再开采集额度。初次注册的公开 Git 换行问题及新请求前的精确字节修正见 D135、IMPLEMENTATION_INDEPENDENT_REVIEW.md。

## 离线复现

Python 3.9 与仓库 `requirements.lock`。仅持有合法同哈希原件的环境可运行完整链；源绑定路径须对应原档案。以下新输出目录不能已经存在，命令不含新的网络采集。

```powershell
python scripts/m12_continue_run.py --config configs/m12_continuation.json --source F:/QuantTrade/Quant-Research/data/raw_m12/gap_repair_resume_v1 --output runs/m12_gap_repair_reproduced --workers 4 --gap-registration configs/m12_gap_repair.json
python review_code/m12/verify_partial_outputs.py --results runs/m12_gap_repair_reproduced
python review_code/m12/verify_final_price_spots.py --results runs/m12_gap_repair_reproduced --source F:/QuantTrade/Quant-Research/data/raw_m12/gap_repair_resume_v1
```

本轮实际输出为 `runs/m12_gap_repair_v1`。4个普通工作进程仅并行处理证券，按固定排序汇总；不计作4个AI agent，不改算法或统计。全长 OBSERVATIONS、SQLite 和原始响应留本地。公开 MONTHLY_IC、逐日期覆盖、候选覆盖和新旧比较表属于派生证据，不构成独立历史交易所全池认证或当年原始发布版本认证。

有限风险回归测试可离线执行：

```powershell
python -m pytest -q -rs tests/test_m12_gap_collect.py tests/test_m12_gap_runner.py tests/test_m12_gap_resume.py review_code/m12/test_gap_repair_independent.py review_code/m12/test_gap_resume_independent.py
```

完整 CI 与最终提交的真实通过/跳过记录见 GitHub 对应 HEAD；源代码版本的 CI 不能代替最终交付 CI。缺少私有原件的测试须明确 skip，不能称作真实行情通过。采集命令和失败尝试属于已执行记录，本文件不授权再次运行来源恢复、扩展日期或重置任何额度。

## 数学与限制

唯一 F10 使用固定参考价格链的105个日对数增量，等于 `ln(P[D-21]/P[D-126])`。不是供应商复权总收益。月末 D 的量额与历史身份要求不变；D+1交易日21:00假定释放，后续标签为 D+2开盘至 D+21收盘，跨开发/验证边界与2025留出均删失。

每月横截面 Spearman、最低8配对；开发72个月、已观察验证36个月完整保留。每期仅一个预定6月循环块95%区间、5,000次、seed=20261201；少于12有效月为null。缺月不填0、不压缩。补齐观察历史可能改变252观察行资格；这不是法定上市龄，不能保证新增来源完全不影响早先资格标签。金融新闻、财务与行业不是本价格信号路线的先决条件，股票执行准入另行保留。
