# Bohrium 阅读01：可回溯的离线 PDF 解析 Skill

作品目录：[submission](submission/)。入口：[SKILL.md](submission/SKILL.md)。重点是多栏阅读顺序：保留字符和坐标，检测栏间空白及跨栏区域，再建立段落、章节、表格和公式记录。

评测时直接读取平台提供的实际 PDF、`case.json`、`task.md` 和资源清单。脚本不下载、不装包、不调用模型。正式结果写入 `/app/output/result.json`，所有契约字段、来源位置、未完成项和变更记录都保留。图表仅定位，不重绘。

## 安装与运行

将 `submission/` 内的文件复制到 `/skills/weekly-skill`，按入口中的 inspect → parse → focused review → finalize 执行。全部依赖来自镜像内已有工具；版本和可用路径按实际 `environment/resources.yaml` 记录。路径和失败处理详见 [使用说明](submission/README.md)，算法候选、阈值与失败边界详见 [选型记录](submission/docs/selection.md)。

## 可复查的作者自测

仓库提供生成真实样例 PDF 的源代码，不包含官方案例、白板或正式答案。运行：

```bash
python -X utf8 authoring/make_fixtures.py
python -X utf8 -B -m unittest discover -s authoring -p test_layout.py
python -X utf8 -B -m unittest discover -s authoring -p test_regressions.py
python -X utf8 -B authoring/test_end_to_end.py --output-root authoring/runs/e2e/local
```

实测记录见 [author_validation.json](submission/execution/results/author_validation.json)：双栏文章、含合并表头与上下标公式的 PDF、纯图像扫描页、加密 PDF，均实际运行过解析脚本。扫描页的低分辨率问题保留为 `partial`，无口令加密文件为 `blocked`。9 项回归测试覆盖 schema 引用、锚点验证、局部页失败、章节识别、离线连接拦截、最终文件哈希同步、时间预算和 Poppler XML 兼容性；3 项几何测试覆盖双栏、三栏和段落边界。

[版式差异记录](submission/execution/results/layout_comparison.json)比较真实样例中的整页 y/x 排序和本流水线排序：79 行中有 361 对相对次序不同、24 处同行跨栏相邻。它说明排序改变发生在哪里，**不是**平台基础 Agent 对照成绩，也不单独证明每个次序正确。另有 5 个实际裁图和 3 个栏/页转接位置的[目视核验记录](submission/execution/results/visual_review.json)。

字符覆盖率衡量文本层内容是否被保留；无法证明原文本层编码本身正确。复杂扫描表格、旋转图中文字和损坏公式可能仍需人工核对。官方三案例成绩只认平台回执，本项目不预报分数。

## 归属与许可证

这是 XvesS 的原创实现，不是上游解析项目的 fork。代码使用 MIT 许可证；预装的第三方库仍遵守各自许可证。参考项目、许可与具体改动列在 [参考与归属](submission/README.md#参考与归属--references-and-attribution)。不复制外部提示词，不随 Skill 分发第三方库或模型。

`submission/trace/` 中包含真实程序事件，以及经过明确筛选与脱敏的作者工具调用记录；不包含系统指令或未公开推理，不声称是完整模型轨迹。作者完整原始输出保留在本地 `authoring/runs/`，未打包成评测答案。
