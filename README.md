# 栖语 · v1.0.0

**面向大学生的个人 AI 助手**　｜　传智杯 Web 国赛　·　绵阳城市学院　·　智维空间队

一份比赛通知来了。三个人能报，临时再加一人呢？报名延期，交作品也跟着延期吗？栖语在你选定的记忆库里核对通知、个人条件和日程。你能看到每条判断的依据，换个条件试一试，再决定是否保存安排。

[技术文档 · 18 页 PDF](docs/栖语-技术文档-v1.0.0.pdf) · [运行与部署](docs/项目指南.md) · [验证记录](docs/verification/v1.0.0.md) · [演示样本](docs/examples/) · [固定版本](https://github.com/HaoTianNiuBi/QiYu/tree/v1.0.0)

![星帆杯演示。DeepSeek 选择了查通知、查证书和找空档，服务端补做资格核对。](docs/verification/contest-v1.0.0.jpg)

## 在 Windows 上运行

已验证 Python 3.14、Node.js 24 和 Edge。在 PowerShell 中执行下面的命令，等待前后端依赖安装完成。已有项目请换用空目录。

```powershell
git clone --branch v1.0.0 https://github.com/HaoTianNiuBi/QiYu.git qiyu
Set-Location qiyu
py -3.14 -m venv code/backend/.venv
.\code\backend\.venv\Scripts\python.exe -m pip install -r code/backend/requirements.lock.txt
npm.cmd --prefix code/frontend ci
.\启动Demo.cmd
```

打开[首页](http://127.0.0.1:5173/)，用[健康检查](http://127.0.0.1:8765/api/health)确认版本 `1.0.0`。基础安装可核对本地通知、调整人数、试排日程和体验[两轮对照](http://127.0.0.1:5173/#trial)。图像识别需本机中文 OCR。**复现检索对照需要两个可选本地模型**，详见[安装步骤](docs/项目指南.md#本地语义检索与复核)。

使用「AI 选工具」、自由问答和官网检索前，在服务端按[空模板](code/backend/.env.example)配置自己的 DeepSeek 密钥。外部请求可能计费。公开仓库不含密钥、运行数据库、真实用户资料或模型权重。

## 跟着国赛视频试一遍

在「学习 → 个人知识库 → 我的资料」上传[原通知](docs/examples/星帆杯设计竞赛通知.txt)和[更正公告](docs/examples/星帆杯设计竞赛更正公告.txt)，类别均选「竞赛通知」。可补充[扫描表](docs/examples/双赛通知扫描.pdf)和[双页证书](docs/examples/双页获奖证书.pdf)，后者选「获奖证书」。先确认识别结果完整。样本均为虚构，日期会随实际时间过期。

| 视频位置 | 操作 | 可以核对的结果 |
| --- | --- | --- |
| 01:06 | 在本库填好学校，再新开对话问学校。问“石竹杯最多几个人？”和“第2页图1是什么奖？” | 校名可追溯到本库设置。扫描表对应 1–2 人。证书第 2 页为《银杏课程》校级一等奖。 |
| 02:19 | 点「竞赛」，输入“我读大二，我们队三个人。帮我对照通知和证书，看看能不能报星帆杯。明天下午还能找出一个半小时，商量一下分工吗？” | 点「开始核对」，在「执行记录」区分本地检查、模型选择和配套检查。无密钥会使用本地路径。 |
| 03:25 | 打开知识图谱，从两份通知核对时间 | 报名更正为 2027 年 3 月 16 日 18:00。作品提交仍为 3 月 28 日 20:00。 |
| 04:07 | 把人数从 3 改成 4，再点「还原」 | 结果变为“不符合”，原因是每队最多 3 人。放宽个人偏好也不能改变人数规定。 |
| 04:51 | 先在明天 13:00 和 16:00 分别安排 90 分钟的课程，再核对空档 | 若中间没有其他安排，可看到 14:30–16:00。打开日程并确认保存才会写入。 |
| 05:42 | 在配置模型的对话中问“想把实验室设备带去做展示，手续找谁办？” | 展开[本轮录屏中的引用](docs/verification/answer-v1.0.0.jpg)，原文为“实验器材的借用由学院资产管理员统一办理。” |
| 06:25 | 进入「试用对照」并选择自测 | 同一人完成手动查找和辅助查找两轮。自测数据不计入学生试用。 |

## 技术实现

| 环节 | 实现 |
| --- | --- |
| 交互 | React 19、TypeScript、Vite、Ant Design、GSAP。[竞赛面板](code/frontend/src/ContestAssistant.tsx)展示执行过程，[条件试算](code/frontend/src/contestScenario.ts)在浏览器重算。 |
| 记忆与资料 | [FastAPI + SQLite](code/backend/main.py)按空间和库隔离。[附件布局](code/backend/attachment_layout.py)保留页、图号和表格行，[原文检索](code/backend/knowledge.py)先检查权限。 |
| 检索增强 | [词项与中文语义检索](code/backend/semantic_retrieval.py)筛出候选，按需用[本地复核模型](code/backend/semantic_rerank.py)重排。明确的日期和指定来源另有核对路径。 |
| 模型与工具 | [Function Calling](code/backend/contest_tools.py)允许模型在受限范围内选择只读工具。[后端](code/backend/contest_assistant.py)决定实际参数、前置步骤和执行顺序。 |
| 原文核验 | [关键字段检查](code/backend/evidence_checks.py)与[公告更正处理](code/backend/notice_updates.py)保留出处，证据不足时提示核实。[日程](code/backend/agenda.py)单独确认写入。 |

## 测试与边界

```powershell
npm.cmd --prefix code/frontend test
npm.cmd --prefix code/frontend run build
Push-Location code/backend
.\.venv\Scripts\python.exe -m pytest -q
Pop-Location
```

本版生产构建和 11 项前端测试通过。基础安装后端 453 项通过、4 项跳过，启用两个本地模型后 457 项通过。混合题中正确资料排第一的题数从原词匹配的 **12/38** 提升至完整检索的 **38/38**。题目是参与调试的虚构样本，结论仅限检索排序。详见[逐题结果、复现命令与局限](docs/verification/v1.0.0.md)。

## 团队

**智维空间队 · 绵阳城市学院**。队长负责后端、数据与部署，两位队员分别负责产品与 AI 融合、前端与交互体验。
