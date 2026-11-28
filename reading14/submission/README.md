# 阅读14 · Nanopublication Evidence Skill

可安装到 `/skills/weekly-skill` 的离线 Skill。入口是 [SKILL.md](SKILL.md)。主打可核验的最小充分证据判据与 QC：候选句切分 → 调用方模型作语义判定 → 逐字证据检查 → 去重/冲突 → 结构校验 → 三个内容图加 Head 图。

作品只提供可复用方法、脚本、词表和明确标注的公开文献示例，不包含平台正式案例或预制正式答案。作者期无法读取 `/input/case.json` 或评测镜像的资源清单；安装后的 Agent 必须先读真实契约。脚本不向任何模型服务发请求，不联网、不安装包；调用方 Agent 在自身上下文中写结构化 draft。

## 使用

复制本目录的文本资源到安装目录，无安装步骤。按 SKILL.md 运行 intake、分节填写 draft、export、validate。Python 3.10+ 的标准库支持核心处理；PDF 解析只使用镜像已声明/已存在的工具。JSON Schema 优先使用已装 jsonschema；无该库时保守校验支持的子集，遇到未知关键词明确失败。

输入、词表、输出契约、异常处理见 [字段字典](docs/fields.md) 与 [输入说明](docs/input.md)。证据算法和限制见 [规则](docs/rules.md)；候选方案、阈值与失败策略见 [选型](docs/selection.md)。公开示例的输入、逐条断言、证据和运行命令见 [示例说明](docs/examples.md)。

导出文件能独立解析；portable validate.py 不依赖作者机器。内容 ID 稳定；同一工作状态重复导出字节一致。全新运行的真实时间不同，所以 publication_info 的时间戳允许不同，不将其纳入内容 ID。标准 RDF 用 reified Statement 保留极性/限定，避免把否定关系误写成正事实；若输入契约指定不同 RDF shape，调用方必须据实适配。

## 检验与边界

作者工程测试覆盖改写引文、错锚点、角色误绑、被动语态、限定丢失、冗余分句、否定、去重、不同条件、冲突、来源缺失、图表位置、间接证据、ID 重复、空分母、RDF 往返和篡改。测试输入与真实文献示例分开标注；工程测试率不等于平台科学正确率。最终实测记录在作者检查报告中，评测成绩只认平台回执。

词面出现不证明蕴含；模型的语义复核也不等于人工审查。存在复杂否定、段落级范围词和别名消解误判的边界。跨图表推论必须带推理链，缺少定位或 OCR 图像核验时保留不确定性。未知元数据不靠互联网猜补。输出不足 20 条真实断言时如实报告数量；独立示例资源中提供 20 条真实文献断言。

## 参考与归属

本作品为 XvesS 的原创实现，代码与原创说明使用 MIT；不分发第三方库或外部提示词。`contracts.py` 在本作者同仓库阅读10工具的基础上复用，后续修改针对本题输入契约；不是对外部项目的 fork。

| 参考 | 许可/归属 | 本作品采用与改动 |
|---|---|---|
| [Agent Skills specification](https://agentskills.io/specification) / [repository license](https://github.com/agentskills/agentskills/blob/main/LICENSE) | 规范/代码 Apache-2.0；文档 CC-BY-4.0，见上游 CONTRIBUTING | 采用 name/description frontmatter 与相对资源布局；全部运行说明原创，不复制提示词 |
| [Nanopublication guidelines](https://nanopub.net/docs/) / [schema source](https://github.com/Nanopublication/Guidelines/blob/master/nschema.html) | schema 文档声明 CC BY-SA 3.0；未打包原规范 | 采用 Head 与 assertion/provenance/publication info 的结构；增加明确极性、条件、证据证书。使用本地 SHA-256 URN，不冒充签名或 Trusty URI |
| [RDF 1.1 TriG](https://www.w3.org/TR/trig/) / [W3C terms](https://www.w3.org/Consortium/Legal/copyright-documents) | W3C Document License，以标准原页声明为准 | 实现完整 IRI + 字符串 literal 的可解析子集及独立往返检查；不复制规范全文或第三方解析器 |
| [PROV-O](https://www.w3.org/TR/prov-o/) | W3C 标准文档条款 | 用 wasDerivedFrom / hadPrimarySource / wasGeneratedBy 描述证据来源，区分原论文作者与抽取器 |
| 公版 Mendel 原始研究的历史英译 | 原出版与英译为公版；数字来源与版次详见 examples/metadata.json | 仅提取可核对的示例片段；自写 20 条标注与复核，不当作正式评测答案 |

维护：schema 和词表随版本显式更新；任何修订都应重跑字节稳定性、引用完整性和反例检查。运行 Agent 不需要访问上述参考地址；所有执行资源均已落盘。
