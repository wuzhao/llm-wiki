# 开发与发布检查

运行时仅读取安装完整性与迁移定义，不依赖 Git。迁移条目不要求覆盖每个版本。普通用户按 [升级策略](../references/upgrade-policy.md) 操作。

安装清单确定性生成与只读检查：

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_project.py --generate-installation
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check_project.py
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python tests/test_semantic_replay.py -v
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests -p test_upgrade_integration.py -v
git diff --check
```

生成命令只更新 references/installation.json，随后仍执行全部项目检查。清单不自哈希，受管集合由脚本确定，缺文件、漏条目、多条目或字节变化均拒绝。版本展示变化只需刷新安装清单。

release-baseline.json 是独立已审核基准，不能由安装生成命令更新。它分别覆盖证据算法、兼容表、schema、复核格式、升级格式与 HTML 提取 AST。初始基准针对 0.3.4 收敛实现审核，历史参照为 0.3.3 提交 b25e9ee。后续改动逐项比较信号：新增迁移仍须审核实际影响及验收，不能以无关旧步骤放行。确认兼容时在 compatibility 的对应信号下登记精确 from、to、contract（compatible-with-live-validation）及真实 tests 路径；运行正反例与旧版记录回归后评审该登记。非兼容变更须实现迁移、验证并经评审更新基准，不能仅写影响文案。升级格式信号改变必须覆盖旧回执与恢复；证据变化按 review-workflow 的真实旧版回归验证，禁止臆造兼容指纹。

发布评审后手工更新基准信号并记录评审依据，再生成安装清单；二者必须分别审查。分发包保留基准以支持离线开发校验，无需 .git。固定样本完整人工语义编译仍按 golden-sample 执行，自动测试不能替代人工批准。
