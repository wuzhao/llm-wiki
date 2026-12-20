# 升级与恢复策略

0.3.4 新增每库独立系统状态和只追加决定。历史 raw、generated.by、库外 reviews.json 及 0.3.1 至 0.3.3 规则兼容表保持原样。证据匹配规则未变，兼容表未新增未经证明的指纹。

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
