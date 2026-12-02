# M13复现与运行绑定

任务原字节：[docs/M13_CODEX_HANDOFF_2026-12-02.md](../../docs/M13_CODEX_HANDOFF_2026-12-02.md)，SHA256 `53fc6f35d560749db811ea037004f18da038a8bd28a3b50f2632c10d3fedbb0d`。

安全公开基准`b1059c26788e5e14d3a1ce813d0ad225ee5cf73c`；等树本地基准`9852f812fd2a706f67f33679ea4ad4b456be1f79`。事前登记公开`b1ec283ec3f6abc69d3a28dcf22fd7cc5607a8ed`对应本地`8c5f3b0df365907a3eab75be6f2bdc3b387e77d0`。实际运行源码先本地冻结于`1bc0b26f8fb471eec08ad3c87a447785956bc3d1`，等树公开`2896527f87e2ca2886e686217f6cb4b34f8bd0c7`，共同tree `fcdb63870ea3a2f5dce423692c40d1cc7cf6e376`。执行期间未改动生产源码。

配置SHA256 `95781efd0f98ba334557516721c1dcef0131ab4c3c07e3077a3e98fd3aa49e84`。实际开始2026-12-02 19:29:49、结束19:30:15（Asia/Shanghai）；普通CPU进程1，约25.95秒。`PROVENANCE.json`记录UTC、Python3.9.19/pandas2.2.3/numpy1.26.4及全部实际源码/输入hash。一次实算无失败或重跑；独立核算不计第二个探索实验。

## 合法本地输入

实际工作树`F:/QuantTrade/Quant-Research-M9`。继承的私有输入目录`runs/m12_gap_repair_v1`内：

| 文件 | 字节 | SHA256 |
|---|---:|---|
| OBSERVATIONS.csv | 271899669 | 0e0007b7a2990edc16c680f26243ed719ce21408350b7ef492be559e014bcd1f |
| quotes.sqlite | 805502976 | 25efc39f68c80f141919b246f52f4e0d3f61cab0e42992aa5f58f294d4f5a0a6 |

同目录PROVENANCE.json和PARTITION_COVERAGE.csv也需与配置hash一致。源收据位于`F:/QuantTrade/Quant-Research/data/raw_m12/gap_repair_resume_v1/SOURCE_RECEIPT.json`，hash `70237974d86617c12cd679b139662af5a2f743dda24c8adceffa813adb386f13`。冻结原件索引`ARTIFACT_INDEX.json` hash `2f1a29b58513cd096dc7136da664f056dca4d73edaa95da9981bfd4009ecf9e9`；本入口只读既有SQLite/缓存，无需重新拼接原始响应。冻结日历为公开fixture `m5_verified_calendar_2015_2024.json`。缺上述合法私有文件时不能由公开IC重建逐股结果。

## 命令

```powershell
python -m pip install -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
python -m pytest -q -rs tests/test_m13_lowvol.py review_code/m13/test_independent.py
python review_code/m13/public_check.py --results reports/m13_lowvol
python scripts/m13_run.py --config configs/m13_lowvol.json --output runs/m13_lowvol_reproduction
python review_code/m13/verify_results.py --results runs/m13_lowvol_reproduction
python review_code/m13/coverage.py --results reports/m13_lowvol
```

既有完成目录拒绝覆盖。输入搬迁只用`--input-run`及`--source-receipt`传递同hash文件；独立核算用`--source`。生产代码硬核配置、输入hash、4745×108网格、日历和末端，不连接市场接口。独立脚本不调用生产资格/分组/IC/区间实现，重算原始字段与输出；合成测试中的生产比较属于另一个明确环节。

公开包可复现8个新增合成断言测试、完整离线测试、聚合月表上的两个区间和分组覆盖汇总；有合法完整私有输入时才能复现逐股资格、实算及原价案例核验。公开CI不拥有私有SQLite/逐股档案，不能称其独立完成真实源复算。真实复算已在本地由非作者完成。

私有新增`runs/m13_lowvol_v1/OBSERVATIONS.csv`哈希见LOCAL_ARTIFACT_HASHES，保持ignored，未上传。公开月表、分组/年度表、SUMMARY、PROVENANCE、hash清单是实际输出的逐字节副本。完整来源、退出权益和可实现账户收益均不因程序通过而获得认证。
