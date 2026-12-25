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

## 格式兼容回归

格式规则见 [OKF profile](../references/okf-frontmatter.md)，用户操作见 [升级策略](../references/upgrade-policy.md)。发布前在隔离临时库和完整安装副本中验证，不操作用户安装或真实库，不在项目内累积每次发布的现场验证报告。

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests -p 'test_okf*.py' -v
```

- 用实际旧版安装生成非空复核记录，再验证旧库正例复用、主张和来源正文或元数据变化失效、格式切换失效，以及只读检查前后文件字节不变。`tests/test_okf_legacy_reuse.py` 覆盖已有 0.3.4、0.3.3 安装；只能登记实验证明的精确规则指纹及已证明的传递兼容关系。
- 兼容别名仅在仍使用 0.2 的库中消费，不能将旧证明用于切换后的 0.3。规则指纹须覆盖 Core 解析、包路径、来源关联、生命周期及升级写入保护；新增取证依赖时同步核对保护范围。
- 新库回归须覆盖摄入、建页、来源追踪、查询、原件更新、复核和 lint，确认旧 raw、生成记录及历史不被批量改写。旧格式夹具明确声明 0.2，不能因新默认改变夹具语义或删除断言。
- 标准包用同名不同内容验证 `/raw/a.md` 只命中 `wiki/raw/a.md`，拒绝越界、编码越界、大小写不匹配与包外符号链接。显式本地关联、页面字节变更后的权限失效、重新关联及伪造来源字段不能越权，也须进入 CLI 回归。
- 覆盖 YAML 标量与嵌套扩展保留、索引元数据保留、时间与生命周期，以及三档信任不能替代独立证据复核。安装清单与可选格式适配保持独立，不为预检新增旧库写入阻断。

使用同一已验证且依赖齐备的解释器生成指纹、运行回归及发布检查。更换解释器时重新比较 AST 指纹并做真实兼容验证，不自动登记跨解释器别名。机械检查和固定样本的 Agent 核对不能替代完整标准认证或所需的人工语义批准。

仅文档变更时刷新受影响的安装清单，执行项目完整性、文档链接、差异及文件格式检查；运行时变更还须运行完整测试和对应语义回归。临时库、安装副本与辅助文件验证后清理，维护者可在项目之外保留验收附件。

## 搜索回归

使用同一解释器、同一组中英文问题和临时生成的页面对比两个版本。下列命令从 Git 导出 0.4.0 作为参照，不切换工作区。临时目录只保留到子进程结束。

```bash
(
  set -eu
  export PYTHONDONTWRITEBYTECODE=1
  baseline=$(mktemp -d)
  trap 'rm -rf "$baseline"' EXIT
  git archive 4a28f73 | tar -xf - -C "$baseline"
  for pages in 100 1000; do
    .venv/bin/python tests/search_benchmark.py --root "$baseline" --size "$pages"
    .venv/bin/python tests/search_benchmark.py --size "$pages"
  done
)
```

样本包含 16 个有目标页的问题和 6 个应无结果的问题，覆盖中英文别名、旧名、章节标题、标签、多目标、冲突、顺带提及及仅存在于元数据的干扰词。两种规模复用同一组问题，通过增加干扰页测试排名稳定性。

| 规模与版本 | 首条命中目标 | 前五条覆盖全部目标 | 误报问题 | 找齐目标最多批次 | 首批 JSON 平均字符数 |
| -------- | --------: | --------: | --------: | --------: | --------: |
| 100 页，0.4.0 | 11/16 | 11/16 | 4/6 | 2 | 1,916 |
| 100 页，0.5.0 | 16/16 | 16/16 | 0/6 | 1 | 1,326 |
| 1,000 页，0.4.0 | 11/16 | 11/16 | 4/6 | 13 | 1,917 |
| 1,000 页，0.5.0 | 16/16 | 16/16 | 0/6 | 1 | 1,327 |

最多批次只统计能找齐全部目标的问题，每批 8 页。0.4.0 完全漏掉两个旧名，0.5.0 均找到替代页。首批字符数包含全部 22 个问题的首批响应，按无缩进 JSON 计，不含另读索引和原文的开销。默认每题重复三次，`median_ms` 统计新建搜索会话到取得首批结果的耗时中位数，不含进程启动、模型推理或阅读。两版普通搜索均扫描全库，按环境记录耗时，不设固定速度阈值。合成样本只检验候选排序与召回，不能代表真实库的问答准确率。

`tests/test_search_navigation.py` 检查目录分页、索引手写内容、替代链、读取错误和只读边界。`tests/test_okf_legacy_reuse.py` 用 0.4.0 在 OKF 0.2、0.3 临时库生成并保存非空复核，核对搜索与升级检查不会写库、改变证据规则或使有效记录失效，原文变化仍需重新核验。
