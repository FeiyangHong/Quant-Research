# M12 局部缺口续作复现

本次为 `M12_LOCAL_GAPS_V1`，注册在 `docs/M12_CONTINUATION_PLAN.md`、`configs/m12_continuation.json` 和本目录原始 `EXPERIMENT_REGISTRY.json`。旧 `reports/m12_market/` 的失败、预算、结果与配置保留；旧全分区入口不会被改标为成功。本次仍只是价格排序研究，不运行股票账户。

公开环境为 Python 3.9 与 `requirements.lock`。公开测试不读取许可证或连接来源：

首条串行未完成执行使用本地 `3e8fa55a4b4fd6f9ab0e8edd4e5c339e9a2368dc` / 公开等树 `23a22fe565a62297dfea009e3cd87afc829e9503`，其partial保留但没有月度IC或SUMMARY。最终有序并行执行使用本地 `27f1f2ff1df12904ad06db43ff25349f32193c84` / 公开等树 `d29cc6335156fd229635709c217572c3e80239d7`，完整树 `df5474917f5ab796a1e315aacb1eb910d8f043de`。复现最终生产代码和哈希时检出后一个公开版本；后续交付只追加报告。并行改变计算调度，不改变因子、配对或固定统计。

```powershell
python -m pip install -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
$m12Tests = @(Get-ChildItem -LiteralPath tests -Filter 'test_m12*.py' | ForEach-Object FullName)
python -m pytest -q -rs @m12Tests review_code/m12
```

已经登记并发起的唯一续采命令如下；它是采集记录，不是授权重复请求、覆盖旧目录或重新分配额度：

```powershell
python scripts/m12_continue_collect.py --config configs/m12_market.json --continuation-config configs/m12_continuation.json --calendar tests/fixtures/m5_verified_calendar_2015_2024.json --sdk-path F:/QuantTrade/Quant-Research/work/data_probe/baostock_sdk --prior-receipt F:/QuantTrade/Quant-Research/data/raw_m12/sample_v2/SOURCE_RECEIPT.json --output F:/QuantTrade/Quant-Research/data/raw_m12/continuation_v1
```

首段发生本地写入中断，普通旧档验收失败原样保留。一次恢复只处理原1199个NOT_ATTEMPTED，沿用原绝对截止和累计预算，命令在独立审查通过后执行；不要重复执行或更换目录来重开额度：

```powershell
python scripts/m12_continue_collect.py --config configs/m12_market.json --continuation-config configs/m12_continuation.json --calendar tests/fixtures/m5_verified_calendar_2015_2024.json --sdk-path F:/QuantTrade/Quant-Research/work/data_probe/baostock_sdk --prior-receipt F:/QuantTrade/Quant-Research/data/raw_m12/continuation_v1/SOURCE_RECEIPT.json --output F:/QuantTrade/Quant-Research/data/raw_m12/continuation_recovery_v1 --engineering-recovery-manifest reports/m12_continuation/TRANSPORT_RECOVERY_REGISTRATION.json
```

持有同哈希原件、失败首段和 sample_v1/v2 祖先档案的机器，可在来源已结束后离线运行；路径依赖原归档，应恢复其绑定路径，输出目录必须不存在。具名补证保留88已计未归档字节和未知响应，不伪造缺END：

```powershell
python scripts/m12_continue_run.py --config configs/m12_continuation.json --source F:/QuantTrade/Quant-Research/data/raw_m12/continuation_recovery_v1 --output runs/m12_continuation_reproduced --workers 4
python review_code/m12/verify_partial_outputs.py --results runs/m12_continuation_reproduced
```

主入口会校验源/预算/计划/投影/配置哈希，保留 2,431 个日线与 108 个月末名单分区的成功、失败、隔离及未尝试状态，再使用已核实响应建本地 SQLite。每个候选仍有完整 108 月记录；缺名单整月成员未知，缺价格按实际数学依赖传播。完整长表、SQLite、原始行情与解码响应仅留本地，不在公开仓库重新分发。`ARTIFACT_HASHES.json`、来源收据和代码溯源用于绑定实际文件；公开聚合表不能替代原始行情审计。

实际最终输出是 `runs/m12_continuation_parallel_v1`。串行目录 `runs/m12_continuation_v1` 标为 `ABORTED_COMPUTE_TIME_FEASIBILITY`；不得把两个目录计作两条完成实验。最终两项独立脚本与审查文档包含在集中交付版本；数值期望不调用作者函数。

统计定义不因缺口改变：每月 F10 与后续价格标签的 Spearman；开发 72 月、已观察验证 36 月分别计算，缺月不压缩；每期最多一个预定六个月循环块区间，5,000 次、seed=20261201，少于 12 个有效月保持区间 null。不将缺行情月份视为零收益，也不把 IC 解释为利润或成本后 Alpha。

共享源码的普通公开 CI 只证明可公开合成/机制测试。旧财报原件和真实账户归档没有公开许可时，相关集成检查明确 skip；不能把 skip 写成真实源通过。最终提交与 CI 状态以集中交付记录和远端对应 HEAD 为准，本文不写自引用提交 SHA。
