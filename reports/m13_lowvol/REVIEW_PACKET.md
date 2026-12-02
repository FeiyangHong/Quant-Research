# M13 集中里程碑审查

研究问题与结果先见[RESULTS.md](RESULTS.md)。实际1次冻结数据价格研究、0账户；两期低波排名IC为正，开发做多价格差为负而验证为正。预登记晋级条件满足，建议提交账户可行性审查，未自动启动后续实验。

| 交付 | 状态与证据 |
|---|---|
| 方案在新结果前冻结 | PASS；公开登记b1ec283ec3f6abc69d3a28dcf22fd7cc5607a8ed，配置hash硬绑定 |
| 真实离线运行 | PASS；4745身份、512460格、202802对；[SUMMARY](SUMMARY.json) |
| 决策日资格与分组 | PASS；禁止F10/旧pair/未来标签筛选，36147合格格缺旧F10；[独立核验](INDEPENDENT_REVIEW.md) |
| 全108月与缺口 | PARTIAL_SOURCE；开发42/72、验证29/36；115缺源日期不补零；[月依赖](MONTH_DEPENDENCIES.csv) |
| 原定统计 | PASS；仅两期各一个95%区间，完整月历循环块，不新增网格 |
| 固定做多对照 | PASS_DESCRIPTIVE；D日选组后统计缺标签，两组可观察分母不同；[逐组表](GROUP_COVERAGE.csv) |
| 独立数值复算 | PASS；独立算法/非作者，真实全部网格及固定5类原价实例；agent不是human |
| 实际账户、成本后收益 | NOT_RUN_NOT_AUTHORIZED；价格标签不能代替成交和账户 |
| 历史来源/退出权益完整验收 | NOT_ESTABLISHED；名单不是独立交易所全名册，下一名单变化不是退出条款 |
| 安全交付 | 公开派生表/源码/哈希，逐股与SQLite留本地；最终SHA/CI见PR交付回执 |

复现入口：[REPRODUCE.md](REPRODUCE.md)。源码/数据/配置/结果hash：[PROVENANCE.json](PROVENANCE.json)、[LOCAL_ARTIFACT_HASHES.json](LOCAL_ARTIFACT_HASHES.json)。测试及跳过项：[VERIFICATION.md](VERIFICATION.md)。资源继承：[RESOURCE_LEDGER.json](RESOURCE_LEDGER.json)。

已验证事实为本固定样本上的价格排序、条件组均值、覆盖和计算一致性；低波的机制、全历史稳健性、成本后可实现性仍是待验证假设。旧M12及ETF档案未改；2025以后、R2/R3、ETF搜索、采购、paper/live关闭。
