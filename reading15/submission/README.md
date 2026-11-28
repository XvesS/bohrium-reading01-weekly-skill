# 阅读15：带证据的文献知识图谱

原创、离线的 Agent Skill，主打概念层对齐、实例隔离和可复查的拒绝合并。论文语义由调用 Skill 的 Agent 阅读判断；Python 标准库负责来源清点、逐字锚点校验、类型约束、事务式增量写入、查询、日志和导出。不是数值复现工具，也不是全自动科学实体识别器。

将本目录内容安装到 `/skills/weekly-skill`，从 [SKILL.md](SKILL.md) 开始。评测输入在 `/input`；工作文件在 `/app/work`；真实产物在 `/app/output`。可在 Python 3.10+ Windows/Linux 运行，无需 pip、账户、网络、数据库或作者机器路径。可选使用预装 jsonschema 完整验证契约；缺少时使用本地严格子集校验，遇到未支持关键字报告错误，不联网安装。

## 最小可运行示例

全部材料是作者创造的玩具语料，不是正式案例或预制比赛答案。示例产生两篇短文、两个抽取批次和三个真实查询：

```sh
python -B examples/demo.py --work /tmp/reading15-demo
python -B validate.py --output /tmp/reading15-demo/output --final
```

Windows 可用 `--work C:/Temp/reading15-demo`。打开生成的 `output/graph/preview.html`，浏览概念/实例及原文证据。示例图谱只在运行时生成，不作为正式输出提交。`examples/demo.py` 也用于说明接口、复现参考图谱和受控对齐反例。

## 产物与限制

`sources.json` 明确论文和文件的关系；节点、边、provenance、合并决定和冲突为 JSONL；机器图为 JSON/GraphML；浏览器预览为无外部依赖 HTML。`queries/*` 包含实际执行记录。`report.md` 首先给出规模、覆盖率、证据绑定、合并/冲突和查询执行统计；`result.json` 按运行时契约序列化，`result.canonical.json` 保留完整内部图谱。

主文结构和元数据不明确时会输出 partial/blocked。`not_reported` 是未报告值，`unresolved` 是实体身份不明，`undetermined` 是查询证据不足，`conflict` 是保留的冲突，含义不同。JSON schema 和逐字校验不能证明科学语义、方向或作者归属；调用 Agent 必须核对这些。覆盖率不等于抽取召回率。所有成绩以平台回执为准，不预报比赛分数。

## 参考与归属

以下资料仅作者期阅读，运行期不得访问。没有复制上游代码、提示词、数据集或依赖包；本项目代码 MIT，维护者 XvesS，版本 1.0.0。

| 参考 | 权利说明 | 本实现采用与改写 |
|---|---|---|
| [Agent Skills specification](https://agentskills.io/specification) | 官方规范文档；相关开源实现 [agentskills/agentskills](https://github.com/agentskills/agentskills) 采用 Apache-2.0；本包未复制实现 | 必要 frontmatter、渐进披露、离线脚本入口 |
| [W3C PROV-DM](https://www.w3.org/TR/prov-dm/) | W3C 文档使用条款；未复制规范文本 | 将来源身份、证据实体、生成过程落实为本地 anchors/provenance/change records；不声称完整实现 PROV |
| [W3C SKOS Reference](https://www.w3.org/TR/skos-reference/) | W3C 文档使用条款；未复制规范文本 | 借鉴概念标签与映射的区分；额外引入不可跨论文合并的实例层；不将词汇相似等同身份 |
| [NISO JATS 1.4 paragraph element](https://jats.nlm.nih.gov/archiving/tag-library/1.4/element/p.html) | NCBI/NLM 官方标签库说明；未分发其 DTD 或正文 | 保留提供的段落 ID、原始线性化文本；不虚构 PDF 页码 |

`scripts/contracts.py` 延续作者同仓库原创契约校验辅助函数，运行依赖已全部放入本目录，不依赖其它赛题目录。运行结果和 author_validation 仅说明合成测试的实际行为；不等同官方三案例、正式 DeepSeek Harness 运行或无 Skill 对照。
