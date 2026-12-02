# M14复现与数据边界

公开基线codex/m13-lowvol@4cc826450e6d9af53c958258c89479a481bb09a9。在M14交付分支安装requirements.lock及本项目；公开代码与实际运行代码有等树提交映射，见REVIEW_PACKET。没有受限原件时可运行单元测试及公开派生物核验，**不能**声称复现真实逐股实算/股票账户。

```powershell
python -m pip install -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
python -m pytest -q -rs tests review_code
python review_code/m14/public_check.py
```

实际合法本地根是`F:/QuantTrade/Quant-Research-M9`，Python为`F:/QuantTrade/Quant-Research/.venv/Scripts/python.exe`。原件在`F:/QuantTrade/Quant-Research/data/raw_m14`，认证凭证不在结果、日志或Git。每个未来复算必须选新输出目录，不覆盖本轮冻结文件；复算会消耗新资源，不在此次交付中重复运行。

|输入|本地路径（研究根相对）|SHA256|
|---|---|---|
|冻结M13逐股观察|runs/m13_lowvol_v1/OBSERVATIONS.csv|b64abc34bb39d53c8241c8300c52919aa630dd7604269c3696fe441afd1e9b36|
|冻结原价SQLite|runs/m12_gap_repair_v1/quotes.sqlite|25efc39f68c80f141919b246f52f4e0d3f61cab0e42992aa5f58f294d4f5a0a6|
|历史日历|tests/fixtures/m5_verified_calendar_2015_2024.json|d2975e5273586d38907a6cb0784a70d0b92261d57cca54cb9015539809538103|
|冻结配置|configs/m14_lowvol_feasibility.json|c9fcc596a52bdd6c3edd394b743f63e4b88946ede67dbb1259817fd4ae4e414c|

实际已执行的入口及输出：

```powershell
python scripts/m14_targets.py --config configs/m14_lowvol_feasibility.json --output runs/m14_feasibility_v1/targets
python review_code/m14/verify_targets.py --report reports/m14_review/INDEPENDENT_TARGETS.json
python scripts/m14_accounts.py --output runs/m14_feasibility_v1/accounts_v2
python review_code/m14/verify_accounts.py --report reports/m14_review/INDEPENDENT_ACCOUNTS.json
python scripts/m14_package.py
```

首版账户输出`runs/m14_feasibility_v1/accounts`原样保留，v2补5个条件退出依赖和公开字段白名单，详见ACCOUNT_AUDIT_REVISION。两版均0股票成交。账户入口只在现有证据下计算意向/阻断并调用主引擎核初始现金；如果未来准入事实变化会明确拒绝继续，要求完成正式研究主链绑定，不能用该脚本的存在代表全股票账户已实现。

本地`targets/RAW_TARGETS.csv`、`PRIVATE_STATIC_LOTS.csv`保留4,800席详细波动/量额/原价/整手；公开仅目标身份优先序和月级派生表。本地`accounts_v2/OPENING_INTENTS.csv`、`PRIVATE_QUOTE_INPUTS.csv`保留报价/ADV；公开`OPENING_INTENTS_PUBLIC.csv`剔除这些原始字段。原始响应与PDF不上传，公开SOURCE_RECEIPT记录URL、请求状态、时间和hash。ARTIFACTS绑定解析表/规则，账户PROVENANCE复核其输入hash。

公开CI核代码、人工构造反例及公开派生恒等式；真实本地独立核验则完整重排全部名单、穷举Decimal整手、从原PDF坐标重建行业表、检查原事件条款以及D日前20日原行情。两者范围明确不同。2025及以后市场/因子/策略序列没有读取；没有新行情、研究信号、收益区间或原ETF重跑。
