# 升级与恢复策略

库内升级回执与只追加决定自 0.3.4 提供，与知识内容格式转换独立。安装技能不改写历史 raw、generated.by 或库外 reviews.json；复核兼容由当前规则实时验证，不因安装成功而自动成立。

0.5.0 调整查询路径和排名，无需迁移页面或重新绑定来源。需要原元数据范围与排序时使用 `--all-metadata`。查询与目录用法见[查询策略](query-policy.md)。

第 1 步：使用实际安装的解释器和脚本，轻量只读检查：

```bash
<PYTHON> <SKILL_DIR>/scripts/upgrade_check.py <KB_DIR>
```

第 2 步：运行相同命令并加 `--deep`，按需扫描历史 HTML 的本地字节、比对重新提取正文，并实时检查库外复核记录。无回执的基线为 unknown。缺失记录是未加载，不表示全部失效；搬库后先定位原 reviews.json，再显式运行只读 `lint_wiki.py <KB_DIR> --review-file <FILE>`。内容变化与规则不兼容仍由现有复核机制判断，未加载不自动导入。

第 3 步：用户明确授权后，加 `--apply --authorized` 持久化分步结果。每次重跑重新检查输入及后置条件，不依赖旧勾选；待办未完成时不更新最近成功版本。已有回执首次应用前保留 `upgrade-state.pre-upgrade.json`，恢复使用 `--restore-state <备份路径> --authorized`，仅恢复回执，不恢复知识内容。混装与回退须先恢复完整安装。

HTML 差异仅输出预览，不自动改历史 raw、批量刷新生成版本或联网抓取。缺字节需用户定位材料；实际来源更新按正常 ingest 授权执行。批量迁移先预览确切范围，备份并取得授权，保留恢复路径。

决定文件使用 `decisions.py <KB_DIR> --scope <范围> --conditions <条件>` 查询。写入使用 `--append <JSON文件> --confirmed`，JSON 包含 decision、scope、conditions、basis、confirmed_by，替代旧决定时加 supersedes。确认者须有对应范围权限，工具不连接独立身份审批系统。有效决定继续使用；条件冲突须提示，旧记录保留。

> ⚠️ 注意：无库外复核文件时诊断为未加载，库级验收检查复核验证契约和兼容表，不把本机可用性持久化，不依赖空 JSON 完成升级。当前实现没有自动语义重审、自动记录导入或内容修复。

清单 format 2 使用受限的条件、前提和验收枚举，未知或矛盾契约直接拒绝。跨版本顺序执行，每步检查后写授权进度，最终输入校验通过后才更新完成版本。默认检查不扫描正文；写前按计划路径及传递来源检查 HTML 影响，未做 deep 也不能绕过。`--write-path <库相对路径>` 可预览实际阻断；`lint_wiki.py` 的 `--fix --lint-files <确切文件> --upgrade-repair` 是显式授权的安全修复入口，仍遵守历史 raw 只读边界。批量计划在首次写入前统一检查，其他路径及只读操作保持可用。

## 可选 OKF 格式适配

Skill 版本与知识库格式版本独立。新库默认 OKF 0.3；每库按 `wiki/index.md` 的 `okf_version` 识别，声明 0.2 或未声明版本的旧库继续原工作流，安装技能和 lint 修复都不自动升级格式。未知格式声明拒绝旧路径回退；这与安装回执的历史基线 unknown 不同。完整规则见 [OKF profile](okf-frontmatter.md#版本选择与-03-规则)。

格式预检是可选只读动作，不构成旧库写入前提：

```bash
"<PYTHON>" "<SKILL_DIR>/scripts/okf_check.py" "<KB_DIR>"
```

结果逐页列出 YAML 标量类型变化、路径含义变化、同名目标和越界，并提供涉及页与目标。工具不转换内容、不授予原件访问权限、不写回执或生成版本，也不重审证据。需要切换格式时先核对这些影响，按明确范围处理路径和数据语义；仅修改索引版本不代表完成适配。旧规则的兼容复核仅限仍为 0.2 的库，不能直接用于切换后的 0.3；旧记录保留作历史，仅按实际变化和失效范围复核，不自动全量重审。

### 本地来源关联

0.3 本地来源由可信本地生产流程关联。参数中的页面和 raw 均为知识库相对完整路径；解释器、脚本及库目录按 preflight 使用绝对路径。

第 1 步：只读获取指定 raw 的稳定 URI：

```bash
"<PYTHON>" "<SKILL_DIR>/scripts/bind_source.py" "<KB_DIR>" raw/a.md --show-uri
```

第 2 步：将输出值填入该页的 `sources[].resource`，核对实际来源并完成页面编辑，再执行关联：

```bash
"<PYTHON>" "<SKILL_DIR>/scripts/bind_source.py" "<KB_DIR>" wiki/summaries/a.md raw/a.md
```

第 3 步：编辑后只读检查关联状态。省略页面可列出全库登记项，包括已删除或改名的页面。确认原件仍匹配后，只续期指定的页面和来源。

```bash
"<PYTHON>" "<SKILL_DIR>/scripts/bind_source.py" "<KB_DIR>" wiki/summaries/a.md --list
"<PYTHON>" "<SKILL_DIR>/scripts/bind_source.py" "<KB_DIR>" wiki/summaries/a.md raw/a.md --renew
```

关联保存在包外 `.llm-wiki/local-sources.json`，每个页面和来源 URI 独立绑定页面字节。旧的整页记录按原指纹逐项读取，首次写入时转换。只读列表和 URI 查询不写文件。续期不会创建新关联，也不会恢复其他来源。新来源或登记丢失时按第 2 步重新核对并关联。外来包自行提供 URI 或本地路径不能授予读取权限。

仅当 `lint --fix` 自身只补齐缺失的标题或类型，且正文和其他元数据保持一致时，保留本次修改前有效的关联。其他页面字节变化需要逐项确认。影响分析出现 `unresolved_local_sources` 时结果可能不完整，按提示修复并重跑。工具不会自动清理失效记录。

重新关联不等于重新核验事实，也不会更新证据复核结论；有效性仍由 lint 的当前主张与依赖校验判断。标准包路径与旧本地路径的区别见 [链接规则](okf-frontmatter.md#版本选择与-03-规则)。安装清单与累积迁移分别维护，不为可选内容格式转换新增强制迁移条目。

## 记录位置与日常操作

默认路径为 `<解析后知识库绝对路径的父目录>/.llm-wiki-reviews/<解析后知识库绝对路径字符串的 SHA-256 十六进制值>/reviews.json`。路径解析采用 `Path(KB_DIR).resolve()`，哈希采用该路径字符串的 UTF-8 字节；终端显示实际位置，普通检查不创建记录。

首次导入前，先核对旧文件所属知识库；旧格式没有归属字段，不能仅凭文件名判断。已真实完成且仍有效的记录按以下命令验证并合并，显式指定文件优先：

```bash
"<PYTHON>" "<SKILL_DIR>/scripts/lint_wiki.py" "<KB_DIR>" \
    --review-file "/outside-kb/completed.json" --save-reviews
```

后续只读检查自动发现默认记录：

```bash
"<PYTHON>" "<SKILL_DIR>/scripts/lint_wiki.py" "<KB_DIR>" --details
```

没有记录时，先运行只读检查并报告缺失路径、待复核工作量及原因；不自动启动全库语义复核。可显式读取已确认归属的旧文件；没有可复用文件时，按工作流导出新模板，实际复核授权范围内的受影响主张后再保存。空模板和失效完成项不能直接导入。详见 [升级增量检查](review-workflow.md#升级增量检查)。

## 0.3.2 HTML 本地筛查

0.3.2 修正 HTML 表格与链接提取。历史材料不自动重写，先使用现存原始字节筛查：

```bash
"<PYTHON>" "<SKILL_DIR>/scripts/upgrade_check.py" "<KB_DIR>" --deep
```

查看 historical-html 的 verified、difference 或 missing-material 及差异预览。原始字节的 SHA-256 必须与素材记录一致；缺失、编码失败或哈希不符均保留待办。禁止以重新联网抓取代替历史证据。需要更新时按 ingest 工作流另行确认来源与范围。

## 迁移与安装

累积迁移仅登记已有库需要额外工作的版本，兼容版本可以没有条目。HTML 修复归于 0.3.2；0.3.3 的 review-reuse 统一验证复核兼容契约，保留 review-fingerprints 作为旧回执别名；0.3.4 初始化系统状态。缺少新格式步骤指纹的旧回执会安全重验一次。安装完整性由 installation.json 独立维护，不作为所有步骤的失效依据。普通查询不扫描全库；深检仅重验定义或相关输入改变的步骤，真实复核仍由 lint 实时验证。
