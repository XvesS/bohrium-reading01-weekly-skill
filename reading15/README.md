# 阅读15｜文献知识图谱构建

作品入口：[submission/SKILL.md](submission/SKILL.md)。把 `submission/` 内容安装到 `/skills/weekly-skill`，即可按准备输入 → 主文图谱 → 新文增量及对齐 → 实际查询 → 校验导出的流程使用。

主打概念对齐与实例隔离：跨篇共享方法/材料术语只合并概念；样品、模型实例、数据集、条件和发现保留来源身份。每个节点和边都有 source_id、组织方 paragraph_id 和原文短引。合并、拒绝合并、身份不明和科学冲突均有独立记录。

运行期完全离线，Python 3.10+ 标准库即可。Agent 负责科学语义抽取；脚本负责约束执行，不能把结构校验通过当成语义正确率。使用示例、限制、来源许可见 [作品 README](submission/README.md)。

```sh
python -B submission/examples/demo.py --work /tmp/reading15-demo
python -B -m unittest discover -s authoring -p 'test_*.py' -v
```

合成例子运行时生成参考图谱，展示共享概念、同名不同样品、指标口径差异、未释义缩写和证据不足查询。所有官方案例、答案与白板都由平台提供；本仓库不分发它们。作者实测记录打包在 `submission/execution/results/author_validation.json`，只报告实际观察，不声称是官方 Harness 分数。

原创实现，MIT 许可证。作者期参考了 Agent Skills、W3C PROV/SKOS 和 JATS 文档，具体改写及归属详见作品 README。
