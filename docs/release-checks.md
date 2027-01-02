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

release-baseline.json 是独立已审核基准，不能由安装生成命令更新。它分别覆盖证据算法、兼容表、schema、复核格式、升级格式与 HTML 提取 AST。0.5.5 使用 0.5.4 提交 `40cb253` 作为已审核基准，另对来源访问、摄入、写入与 lint 编排检查完整 AST。升级信号包含迁移清单及执行脚本。声明证据兼容时，兼容表必须显式包含上一版指纹。发布时同步核对两份 README 的版本徽章。后续改动逐项比较信号：新增迁移仍须审核实际影响及验收，不能以无关旧步骤放行。确认兼容时在 compatibility 的对应信号下登记精确 from、to、contract（compatible-with-live-validation）及真实 tests 路径；运行正反例与旧版记录回归后评审该登记。非兼容变更须实现迁移、验证并经评审更新基准，不能仅写影响文案。升级格式信号改变必须覆盖旧回执与恢复；证据变化按 review-workflow 的真实旧版回归验证，禁止臆造兼容指纹。

发布评审后手工更新基准信号并记录评审依据，再生成安装清单；二者必须分别审查。分发包保留基准以支持离线开发校验，无需 .git。固定样本完整人工语义编译仍按 golden-sample 执行，自动测试不能替代人工批准。

## 打包与本地分发

从开发目录分发时，用 `git archive HEAD --output=/path/to/llm-wiki.tar` 导出已提交版本，再解包到新的安装目录。归档只包含受版本管理的文件，不携带被忽略的 `scratch/` 报告、`.venv/`、缓存或 `.env`，未提交修改也不会进入归档。先核对暂存、未暂存与未跟踪内容，避免把工作区验证结果误当成归档内容。

保留开发目录中的验证报告；在解包后的安装中，按 [前置检查](../references/preflight.md) 使用同一 Python 3.10+ 解释器安装 `requirements.txt` 依赖并验证工具。分发副本不能覆盖已有知识库，替换安装后立即按 [升级策略](../references/upgrade-policy.md) 检查。

## 跨版本检查

在完整 Git 克隆中运行测试。GitHub Actions 在 Ubuntu 与 macOS 上分别运行 Python 3.10、3.13，单个环境失败时其余任务继续。历史回归通过 `git archive` 读取旧提交，检出深度设为 `fetch-depth: 0`。浅克隆可先用 `git fetch --unshallow` 补齐历史。

历史版本的复核保存命令含 Python 3.10 无法解析的嵌套引号。CI 用 Python 3.13 解包并运行历史脚本，避免依赖早期 Python 3.10 缺少的解包参数。解包保留 `--filter data`，失败时直接报错。当前版本的检查、测试、复核读取与失效判断均使用矩阵指定的解释器。本地复现时为两个解释器分别安装 `requirements.txt`，并将 `LLM_WIKI_LEGACY_PYTHON` 指向已安装 PyYAML 的 Python 3.13。该变量仅用于开发测试，用户运行 Skill 无需安装第二个解释器。

```bash
export LLM_WIKI_LEGACY_PYTHON="/path/to/python3.13"
export PYTHONDONTWRITEBYTECODE=1
python3.10 scripts/check_project.py
python3.10 -m unittest discover -s tests -v
"$LLM_WIKI_LEGACY_PYTHON" scripts/check_project.py
"$LLM_WIKI_LEGACY_PYTHON" -m unittest discover -s tests -v
```

0.5.1 起发布信号使用 `canonical_ast` 忽略解释器新增的空字段。以 0.3.4（`3dc082a`）和 0.5.0（`61ea124`）分别核对原始基准与已批准的变化后，按相同源码重算 schema、复核格式、升级格式及 HTML 四项。保留原有兼容关系和验证条件，证据指纹与复核兼容表不变。若日后新增解释器导致信号不同，应检查差异并运行旧记录回归，不能直接覆盖基准。

## 格式兼容回归

格式规则见 [OKF profile](../references/okf-frontmatter.md)，用户操作见 [升级策略](../references/upgrade-policy.md)。发布前在隔离临时库和完整安装副本中验证，不操作用户安装或真实库，不在项目内累积每次发布的现场验证报告。

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests -p 'test_okf*.py' -v
```

- 用实际旧版安装生成非空复核记录，再验证旧库正例复用、主张和来源正文或元数据变化失效、格式切换失效，以及只读检查前后文件字节不变。`tests/test_okf_legacy_reuse.py` 覆盖 0.3.3、0.3.4、0.4.0 以及 0.5.0 至 0.5.4 的归档安装；只能登记实验证明的精确规则指纹及已证明的传递兼容关系。
- OKF 0.2 和 0.3 各自在同格式升级时按精确兼容别名实时核验。切换格式后不能沿用 0.2 的复核证明。规则指纹须覆盖 Core 解析、包路径、来源关联、生命周期及升级写入保护；新增取证依赖时同步核对保护范围。
- 新库回归须覆盖摄入、建页、来源追踪、查询、原件更新、复核和 lint，确认旧 raw、生成记录及历史不被批量改写。旧格式夹具明确声明 0.2，不能因新默认改变夹具语义或删除断言。
- 标准包用同名不同内容验证 `/raw/a.md` 只命中 `wiki/raw/a.md`，拒绝越界、编码越界、大小写不匹配与包外符号链接。显式本地关联、页面字节变更后的权限失效、重新关联及伪造来源字段不能越权，也须进入 CLI 回归。
- 覆盖 YAML 标量与嵌套扩展保留、索引元数据保留、时间与生命周期，以及三档信任不能替代独立证据复核。安装清单与可选格式适配保持独立，不为预检新增旧库写入阻断。

每个目标环境使用同一解释器生成当前版本指纹、运行当前工具及发布检查。更换解释器时重新比较 AST 指纹并做真实兼容验证，不自动登记跨解释器别名。机械检查和固定样本的 Agent 核对不能替代完整标准认证或所需的人工语义批准。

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
