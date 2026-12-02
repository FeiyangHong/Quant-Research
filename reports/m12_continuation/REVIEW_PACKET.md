# 集中审查入口

先读[投资研究结果](RESULTS.md)：固定F10的条件价格排序关系、两期有效月与不确定性，不能解释为收益或股票账户绩效。

- [全部108月指标](MONTHLY_IC.csv)、[证券覆盖](COVERAGE.csv)、[2539分区终态](PARTITION_COVERAGE.csv)、[精确来源失败](SOURCE_FAILURES.csv)、[缺口影响窗口](MONTH_DEPENDENCY_COVERAGE.csv)。
- [最终独立审查](FINAL_INDEPENDENT_REVIEW.md)、[原写入故障与恢复审查](TRANSPORT_INDEPENDENT_REVIEW.md)、[测试和CI范围](VERIFICATION.json)。
- [实际源码/数据溯源](PROVENANCE.json)、[原始本地文件哈希](LOCAL_ARTIFACT_HASHES.json)、[源证据](SOURCE_EVIDENCE.json)、[实际资源](RESOURCE_LEDGER.json)、[执行历史](RUN_HISTORY.json)、[复现说明](REPRODUCE.md)。

原EXPERIMENT_REGISTRY是新请求前快照；RUN_REGISTRATION是原串行执行前绑定；COMPUTE_RECOVERY_REGISTRATION是唯一有序并行计算恢复登记。它们不改写为事后注册或重复完成实验。真实来源/全长观察/SQLite保留本地，公开派生件不可冒充完整PIT认证。最终远端提交与对应CI通过PR5/最终交付回复核验，不自动合并main。
