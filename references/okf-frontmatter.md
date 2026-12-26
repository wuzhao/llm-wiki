# OKF Frontmatter Profile

本文件定义 LLM Wiki 对 [Open Knowledge Format v0.3](https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md) 的本地 profile。

## 版本选择与 0.3 规则

Skill 0.5.1 与 OKF 格式版本 0.3 独立。新库索引声明 `okf_version: "0.3"`；运行时按每库 `wiki/index.md` 的声明识别；既有索引声明 0.2 或未声明版本时继续使用旧解析，lint 与 `--fix` 不升级版本。未知声明拒绝来源扫描和旧路径回退，不猜测或改写。

- 0.3 使用隔离 YAML 1.2 Core 解析：`010` 为 10，`0o10` 为 8，`1:30`、`Yes`、`on` 与纯日期为字符串；重复键及未知标签拒绝。未知字段、嵌套扩展与未修改标量保留原始文本。
- 0.3 标准路径统一以 `wiki/` 为包根，`/raw/a.md` 如存在只表示 `wiki/raw/a.md`；无前导 `/` 的路径从当前页目录起算。URI 百分号解码后进行大小写、隐藏路径、越界和符号链接边界校验。普通链接、图片和 `sources[].resource` 共用解析规则，不能借 `/wiki/` 前缀或 `../../raw/a.md` 读取包外原件。
- 标准 Markdown 链接优先。Wikilink 是本地扩展，0.3 中也不能越出包。旧 0.2 的 `/raw/a.md` 仍表示同级 `raw/a.md`，旧 `/wiki/` 及 Wikilink 规则保持原有含义。
- 本地原件使用稳定的 `urn:llm-wiki:source:<标识>`，在包外 `.llm-wiki/local-sources.json` 显式关联到受约束的 raw 素材页。标准解析器视 URI 为外部资源，不跟随本地路径；来源图仅复用由可信本地流程为页面当前完整字节建立的关联。外来包仅提供 URI、采集字段或本地路径不产生权限；除 lint 自身安全补齐标题或类型外，页面字节变化或映射丢失时，本地访问关联失效，须按 [升级策略](upgrade-policy.md#本地来源关联) 重新关联，不能把关联当作证据复核。
- 根索引可包含 `title`、`description`、`license` 和未知扩展；初始化不赋予知识内容 MIT 许可，修复与重建保留原有 frontmatter。代码的 MIT 许可不代表知识内容许可。
- `tags`、`sources`、`verified` 支持对应单项形式；本地严格 profile 的目录类型、推荐字段及关键小节提示不等于标准消费者拒绝未知类型或字段。
- 时间字段允许纯日期（UTC 零时）或带时区 RFC3339，不接受无时区日期时间。`generated.at` 是最新实质内容改动时间，不能为格式刷新或编辑时间机械重写。`verified` 每项需要 `by/at`；早于实质改动的事件留作历史，不计入当前 unverified、machine-confirmed、human-reviewed 三档信任。信任不替代独立证据复核。
- `stale_after` 无效时不能当作新鲜。当前搜索排除 `deprecated` 与未知 status，`--history` 保留历史检索。`superseded_by` 只在废弃页上指向一个替代页面，空值按缺失处理，检查坏链、越界与循环，保留旧页而不自动删除或替换。

以下 0.2 规则只用于旧库；raw 仍属于独立本地 profile。

## OKF 0.2 基线

- 概念文档是带 YAML frontmatter 的 UTF-8 Markdown 文件。
- `type` 是概念文档唯一始终必填的字段。
- `title`、`description`、`resource` 与 `tags` 是推荐字段。
- `sources`、`generated`、`verified`、`status` 与 `stale_after` 是可选的来源、信任和生命周期字段。
- `generated.by` 和 `verified[].by` 使用 actor 约定：Agent 或工具写为 `<producer>/<version>`，人工写为 `human:<id>`，自动过程写为 `process:<id>`。
- 所有 OKF 时间字段使用带明确 UTC offset 的 ISO 8601 datetime。
- 允许生产者增加自定义字段，消费者应在往返写入时保留未知字段。

## LLM Wiki profile

### wiki 概念文档

适用于 `wiki/summaries/`、`wiki/entities/`、`wiki/concepts/`、`wiki/analyses/`、`wiki/hubs/` 和 `wiki/overview.md` 下的概念文档：

- `type` 必填，并与 `schema.json` 的路径类型映射一致。
- 本项目 lint 推荐 `title`、`description` 与 `tags`；`resource` 只在存在 canonical URI 时使用。
- 新模板用 `generated.at` 记录最后一次有意义的内容变更。
- 新模板用 `sources` 记录来源，并用 `verified` 记录核验事件。
- `status` 只使用 `draft`、`stable` 或 `deprecated`；缺失时按 `stable` 解释。
- 本地 profile 支持可选 `aliases` 字符串数组供搜索使用；`sources[].body_sha256` 记录实际读取的来源正文指纹，可选 `sources[].fragments` 记录所引标题章节的指纹与位置，`sources[].historical: true` 表示该来源仅支撑明确保留的历史内容。片段格式、逐条证据引用与依赖更新见 `provenance-policy.md`，不改变 OKF 的最小必填要求。

### 来源摘要的提炼状态

`wiki/summaries/` 支持可选扩展 `synthesis`，不改变 OKF 的最小必填要求。其他知识页不需要复制此字段：

```yaml
synthesis:
  reviewed_sha256: <synthesis_wiki.py 返回的本页检查指纹>
  # reviewed_in: <实际完成本批检查时工具返回的 review_id>
  deferred:
    - name: 缓存失效
      type: concept
      aliases: [cache invalidation]
      reason: 仅说明需要失效策略，尚无策略定义或适用条件
      next_when: 新素材提供具体策略、边界或实例时重新检查
```

- `reviewed_sha256` 覆盖摘要正文、标题、别名和来源引用，不包含 `synthesis` 自身；只能在实际检查后记录工具给出的当前值。
- `reviewed_in` 记录本页实际参与的检查轮次，局部检查与全库检查均填写工具的 `review_id`，用于避免同一证据范围反复检查。它不表示人工验证或独立证据数量。
- `deferred` 必须是数组，无值得保留的候选时使用 `[]`。每项的 `name`、`type`、`reason` 和 `next_when` 必填；`type` 为 `entity` 或 `concept`，可选 `aliases` 为字符串数组。
- 字段缺失的旧摘要进入待检查清单，不自动补齐；字段格式错误或指纹不一致按 `lint-policy.md` 报告，禁止自动伪造检查记录。具体触发与建页标准见 `synthesis-policy.md`。

### bundle index

`wiki/` 是知识 bundle 根目录，`wiki/index.md` 是 OKF 0.2 的根 index：

- frontmatter 声明 `okf_version: "0.2"`；已有标题、许可及扩展保留，不自动删除。
- index 不要求 `type`、`title`、`description`、`tags` 或时间字段。
- index 的正文按分区列出内容页，空知识库的分区可以为空。

### raw 素材页

`raw/**/*.md`（不含 `raw/assets/` 下的附件）是知识 bundle 之外的摄入存储，使用独立 raw profile。附件即使是 Markdown 文件也不按素材页解析、校验或自动修复：

- `type` 必填，固定由路径推断为 `source-material`。
- `title` 用于辨识素材，最新 raw 缺失时 lint 可以安全补齐；历史 raw 仅报告，不补齐。
- `resource` 统一记录来源 URL 或本地文件路径。本地文件另用 `source_file_path` 与 `source_file_sha256` 记录当前位置及校验指纹；新摄入的库内文件使用知识库相对路径，库外文件使用绝对路径。`source_capture_path` 保留本次采集时的原始绝对输入路径，仅作历史记录，不用于定位或身份计算。
- `timestamp` 表示采集时间，是 LLM Wiki 自定义字段，不是 OKF 0.2 推荐字段。
- `source_id`、`source_version`、`supersedes` 分别记录来源身份、版本与前一快照的知识库相对路径；有效的已存 `source_id` 优先，不随路径或 URL 变化重算。没有身份的旧页面仍按原有路径或 URL 规则推导，不批量改写历史。`content_sha256` 用于相同内容提醒，`body_sha256` 用于检测 raw 正文是否改变。迁移与显式接续见 `ingest-policy.md`。
- URL 的 `source_snapshot` 使用知识库相对路径，指向 `raw/assets/` 中的原始响应；`source_snapshot_sha256` 校验响应字节，`source_media_type`、`source_encoding`、`resolved_url` 与 `extraction_version` 描述提取过程；这些都是本项目扩展。
- 附件提取文本通过 `--attachment` 关联已保存原件，复用 `source_snapshot` 和 `source_snapshot_sha256`；不为人工提取伪造 URL、编码或提取器版本。
- lint 不要求 raw 提供 wiki profile 的 `description`、`tags`、`generated`、`verified`、`status` 或 `stale_after`。
- 首次摄入正常生成元数据；既有 raw 正文连同链接、空白和换行保持只读。显式 `lint --fix` 仅为最新 raw 补齐可确定的 `type` 与 `title`，保留来源地址、采集时间及未知字段；历史 raw 整个文件只读。最新与历史均检查 frontmatter 结构及保存内容完整性，历史 raw 跳过正文链接、`sources` 和关键小节检查，详见 `lint-policy.md` 的「raw 快照检查范围」。其他元数据纠正须有来源依据并记录日志，不能猜测地址或时间。

### 系统页

- `wiki/overview.md` 作为普通概念文档，使用 `type: overview`。
- `wiki/logs/YYYYMM.md` 不是 OKF 保留文件名 `log.md`，使用 `type: operation-log`；lint 不要求日志提供内容页的推荐字段。

## 链接扩展

0.3 的包路径规则见上文「版本选择与 0.3 规则」。以下仅适用于旧 0.2 本地库：OKF 推荐标准 Markdown 链接，LLM Wiki 同时支持 Obsidian Wikilink 作为本地扩展；可移植性优先的内容应使用标准 Markdown 的 bundle-root 绝对路径或相对路径。

wiki 内的 `/concepts/example.md` 指向 `wiki/concepts/example.md`。以配置中 raw、assets 或 wiki 根路径开头的绝对链接保留知识库根语义，例如 `/raw/source.md`、`/wiki/concepts/example.md`；其他相对路径以当前文件所在目录解析。正文与 `sources[].resource` 共用此规则，Wikilink 沿用既有规则。

本节仅定义旧 0.2 的本地扩展；0.3 使用上文的包边界规则：

- 页面身份使用知识库相对完整路径，不以文件名代替。
- wiki 内省略根前缀的 Wikilink 以 wiki 为根，例如 `[[concepts/example]]`；raw 内省略前缀的 Wikilink 以知识库为根。显式写出 `raw/`、`raw/assets/`、`wiki/` 或前导 `/` 时，Wikilink 以知识库为根。
- Wikilink 可省略 `.md`，并使用 `#标题` 或 `#^块标识`；标准 Markdown 链接按实际路径解析。
- 无法直接解析的同名链接仅作为候选，唯一性与修复边界见 `lint-policy.md`，不能把唯一候选当成已有效的路径。

例如位于 `wiki/concepts/a.md` 的 `[示例](/concepts/example.md)` 与 `[[concepts/example]]` 均指向 `wiki/concepts/example.md`；`[原文](/raw/source.md)` 指向 `raw/source.md`。

## 示例

```yaml
---
type: concept
title: 向量数据库
description: 面向语义检索与 RAG 场景的向量索引与召回能力。
tags: [concept, retrieval, rag]
generated: { by: llm-wiki/0.1.0, at: 2026-09-14T08:30:00Z }
status: stable
sources:
  - id: source-summary
    resource: ../summaries/vector-database.md
verified:
  - { by: human:reviewer, at: 2026-09-14T09:00:00Z }
stale_after: 2027-03-14T00:00:00Z
---
```

## 兼容与校验

- 无法解析的 YAML 只报告，不自动重写。
- `source_url` 是旧 raw 扩展字段，不是 OKF 标准字段。无已存身份时，URL 身份推导优先使用 `resource`，未提供 `resource` 时才兼容读取旧 `source_url`；不将本地路径或其他非 URL 的 `resource` 回退为旧 URL。两字段同时存在且值不一致时，lint 报告中等问题，不自动覆盖或删除；历史文件无需批量重写。
- 旧 wiki 页面中的 `timestamp`、`verified_at` 与 `last_reviewed` 仍可用于陈旧性判断，但新模板不再生成这些字段。
- profile 的具体 lint 行为见 `lint-policy.md`，路径到 `type` 的映射和 OKF 版本见 `schema.json`。
