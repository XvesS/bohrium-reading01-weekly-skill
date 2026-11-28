# 阅读14｜Nanopublication

作品入口：[submission/SKILL.md](submission/SKILL.md)。将 `submission/` 的内容安装到 `/skills/weekly-skill`，依次执行输入定位、候选断言语义判定、证据绑定、QC 和契约导出。

主打可复查的证据最小充分性：逐字锚点、角色覆盖、逐分句删除证书，以及明确区分机械检查与模型语义判断。每条断言有可证伪观察、极性、限定、证据、来源版本和稳定内容标识；支持重复合并、冲突保留与 JSON/JSON-LD/TriG 导出。

运行期离线，Python 标准库为核心；PDF 和完整 JSON Schema 校验只使用已预装工具。规范、许可证和复用边界见 [作品说明](submission/README.md)。公开文献示例与平台正式案例分开；本仓库不含正式答案。

作者工程检查：

```sh
python -X utf8 -B reading14/authoring/test_core.py
python -X utf8 -B reading14/authoring/test_intake.py
```

两个命令从仓库根目录执行。完整示例命令见 [示例说明](submission/docs/examples.md)。作者测试证明实现性质，不是官方三案例正确率或相对基础 Agent 增益；后者只认平台正式评测。
