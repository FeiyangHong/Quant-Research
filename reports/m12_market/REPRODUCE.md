# M12复现范围

公开分支`codex/m12-market-price-volume`。公开基线`188b1d19d4fbdf987a12306140852231d1671fdf`；本地生产代码冻结提交的完整SHA见VERIFICATION.json。初始计划、配置和传输修正的本地/公开等树提交映射见REGISTRATION_COMMITS.json。最终交付HEAD以PR5及交付回复核验的远端为准，不能用文档内自引用SHA冒充最终HEAD。

Python3.9与requirements.lock；从仓库根目录执行。以下离线测试不需要许可证，也不连接供应商：

```powershell
python -m pip install -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
python -m pytest -q -rs tests review_code
```

仅本轮验证可用：

```powershell
python -m pytest -q tests/test_m12_collection.py tests/test_m12_sample_gate.py tests/test_m12_market_price_volume.py tests/test_m12_runner.py review_code/m12/test_market_price_independent.py
```

已完成的实际来源调用由scripts/m12_collect.py生成。首轮旧配置和每次失败在本地`F:/QuantTrade/Quant-Research/data/raw_m12/sample_v1`；唯一修正轮在`sample_v2`。不要为了复现结果重发请求，或删除目录重置预算。两份去原始行情的收据与请求账本在本报告目录；原件、投影、源SDK和大文件未获公开再分发授权，继续本地保存。

在拥有同hash本地原件的机器，可离线重做样本审计，必须使用一个尚不存在的输出文件：

```powershell
python scripts/m12_sample_gate.py --config configs/m12_market.json --calendar tests/fixtures/m5_verified_calendar_2015_2024.json --receipt F:/QuantTrade/Quant-Research/data/raw_m12/sample_v2/SOURCE_RECEIPT.json --active-hours-used 3.2 --m11-receipt F:/QuantTrade/Quant-Research/data/raw_m11/m11_price_volume_v3/SOURCE_RECEIPT.json --output work/m12/reproduced_source_gate.json
```

3.2是本次门禁时的累计会话消耗保守上界，不是新的继续额度。当前输出应为BLOCKED_SOURCE_SAMPLE；没有生成ALLOW_FULL_COLLECTION，也没有启动full采集。完整源全档研究入口为：

```powershell
python scripts/m12_run.py --config configs/m12_market.json --source <已经完整准入的full目录> --output <尚不存在的新运行目录>
```

这个命令在当前sample_v2上会拒绝，不能将sample状态改成COMPLETE/full绕过。通过后会校验2,539分区、配置/日历/账本/祖先、原件与逐值投影，使用SQLite输出完整OBSERVATIONS.csv、COVERAGE.csv、MONTHLY_IC.csv、SUMMARY.json、PROVENANCE.json和ARTIFACT_HASHES.json；本轮这些真实研究产物**未生成**。公开CI验证合成算术、来源合同和拒绝条件，不是公开原始行情全量回放。

SOURCE_COVERAGE.csv的行数是完整响应解析行数；失败的0只表示未取得可解析行，其市场股票数仍未知。PRIOR_FOUR_GAPS.csv只证明固定日期出现情况。SUMMARY/收益不以零占位，未运行状态和null指标统一见EXPERIMENT_REGISTRY.json。
