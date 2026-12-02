# M12 固定缺口修复集中审查入口

**主要研究回答：当前F10仍未获正向排序证据，不晋级。** 真实价格研究1次、股票账户0条。开发31/72有效月，平均RankIC0.010513、95%[-0.044405,0.053244]；已观察验证由6/36增至29/36，均值−0.020840、95%[-0.066379,0.036417]。两期均INCONCLUSIVE。IC不是收益率；此前正均值和全部负面结果均保留。

|本轮工作|状态|可核证据|
|---|---|---|
|会话与采集保护|PARTIAL：原三探针失败，恢复后短时同连接成功|FINAL_SOURCE_INDEPENDENT_REVIEW.json、TRANSPORT_RECOVERY_REVIEW.md|
|固定259缺口补采|PARTIAL：145成功；原时间边界停止|SOURCE_DECISION.md、SOURCE_FAILURES.csv、BEFORE_AFTER_PARTITIONS.csv|
|真实条件价格研究|PASS_EXECUTED：4,745身份、108月、182,215配对|SUMMARY.json、MONTHLY_IC.csv、PROVENANCE.json|
|独立数值与旧值保持|PASS：两个原区间、固定原件案例、旧数值/配对保留|INDEPENDENT_REVIEW.md及三份独立JSON|
|当前信号的正向证据|INCONCLUSIVE；不晋级|RESULTS.md、DESCRIPTIVE_REVISION_ATTRIBUTION.json|
|下一轮、股票账户及留出|NOT_STARTED / CLOSED|NEXT_RESEARCH_DECISION.md|

首先阅读 [RESULTS.md](RESULTS.md)。逐日源覆盖见PARTITION_COVERAGE.csv，逐月依赖见MONTH_DEPENDENCY_COVERAGE.csv，逐身份覆盖见COVERAGE.csv。缺少日线115日明确保留；完整来源认证、费用和真实账户并未通过，不能把工程PASS概括成可交易Alpha。

实际源与累计预算见 [RESOURCE_LEDGER.json](RESOURCE_LEDGER.json)；复现命令和原件许可边界见 [REPRODUCE.md](REPRODUCE.md)。实际代码/数据/配置/产物哈希分别在PROVENANCE、RUN_REGISTRATION、SOURCE_EVIDENCE、LOCAL_ARTIFACT_HASHES和DELIVERY_ARTIFACT_HASHES中；安全公开/本地提交对应见REGISTRATION_COMMIT_MAP。

公开分支 `codex/m12-market-price-volume`，沿既有安全公开父提交追加，未force push、推送受限原件或合并main。生产/运行登记CI已核验；最终交付SHA和该HEAD的CI见GitHub提交检查及本轮交付回执，不能用先前CI冒充最终HEAD结果。
