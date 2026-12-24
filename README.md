# 栖语 · v1.0.1

**一款越用越懂你的长期智能助手**　｜　传智杯 Web 国赛 · 绵阳城市学院 · 智维空间队

换个对话，学校、专业和获奖经历还要再讲一遍吗？

在栖语里，你可以直接聊天，把愿意留到下次用的信息放在记忆库，把证书和通知交给个人知识库。下次只说“帮我写两句自我介绍，提一下我得过的奖”，栖语就能结合之前的自述和证书写出介绍。点开来源，还能核对哪句话是自己说的，哪项奖写在证书的哪一页。

[技术文档 · 20 页 PDF](docs/栖语-技术文档-v1.0.1.pdf) · [运行与部署](docs/项目指南.md) · [验证记录](docs/verification/v1.0.1.md) · [六份虚构样本](docs/examples/) · [固定版本](https://github.com/HaoTianNiuBi/QiYu/tree/v1.0.1)

![04:04 起，学习库里的新对话。回答下方可查看一份证书和两条聊天记忆。](docs/verification/answer-v1.0.1.jpg)

## 在 Windows 上运行

已验证 Python 3.14、Node.js 24 和 Edge。在 PowerShell 中执行下面的命令，等待前后端依赖安装完成。已有项目请换用空目录。

```powershell
git clone --branch v1.0.1 https://github.com/HaoTianNiuBi/QiYu.git qiyu
Set-Location qiyu
py -3.14 -m venv code/backend/.venv
.\code\backend\.venv\Scripts\python.exe -m pip install -r code/backend/requirements.lock.txt
npm.cmd --prefix code/frontend ci
.\启动Demo.cmd
```

打开[首页](http://127.0.0.1:5173/)，用[健康检查](http://127.0.0.1:8765/api/health)确认版本 `1.0.1`。基础安装可核对本地通知、调整人数、试排日程和体验[两轮对照](http://127.0.0.1:5173/#trial)。图像识别需本机中文 OCR。**复现检索对照需要两个可选本地模型**，详见[安装步骤](docs/项目指南.md#本地语义检索与复核)。

使用「AI 选工具」、自由问答和官网检索前，在服务端按[空模板](code/backend/.env.example)配置自己的 DeepSeek 密钥。外部请求可能计费。公开仓库不含密钥、运行数据库、真实用户资料或模型权重。

## 跟着国赛视频试一遍

使用空白的「学习」库。完整演示需要自己的 DeepSeek 配置、中文 OCR 和两个本地模型。全部样本均为虚构，日期会随时间过期。

| 位置 | 试一试 | 看什么 |
| --- | --- | --- |
| 00:33 | 用分析模式问“项目汇报只有五分钟，时间怎么分配？请用两句话回答。”再问“要是演示就得花三分钟呢？” | 追问沿用五分钟总长。还可选择共情、挑战或自动。 |
| 01:20 | 说“我在绵阳城市学院读大二，学的是数字媒体技术。”打开记忆台账。 | 学籍和专业能回到同一句原话。试试“这次不要参考个人资料”，再换一轮提问。 |
| 02:21 | 在「我的资料」上传[双页证书](docs/examples/双页获奖证书.pdf)，选「获奖证书」。识别完成后问“双页获奖证书，第2页图1，写的是什么奖？” | 《银杏课程》校级一等奖。第 1 页是《青竹计划》省级二等奖。 |
| 03:20 | 将[考试安排](docs/examples/教务处%20·%20考试安排.txt)作为「其他资料」上传，在资料搜索里输入“上次没考过，再考的时间谁来通知？” | 命中“补考安排将在开学后第二周由教务处公布。” |
| 03:41 | 上传[原通知](docs/examples/星帆杯设计竞赛通知.txt)和[更正公告](docs/examples/星帆杯设计竞赛更正公告.txt)，均选「竞赛通知」。查看知识图谱和资料对比。 | 报名改到 2027 年 3 月 16 日 18:00，交件仍为 3 月 28 日 20:00。 |
| **04:04** | **在同一库新建对话，只问“帮我写两句自我介绍，提一下我得过的奖。”** | 不重传文件、不重述个人信息。对照两条记忆和一份双页证书，检查项目与奖项是否一一对应。 |
| 04:58 | 按[操作指南](docs/项目指南.md)预填明天的课程，再打开「竞赛」。问“我们能不能报星帆杯？明天下午能不能找出一个半小时开会？”确认大二、3 人，打开「AI 选工具」。 | [本次实录](docs/verification/contest-v1.0.1.jpg)中，DeepSeek 选了查通知、找空档，系统补做核资格。改为 4 人会超过上限，点击「还原」撤回试算。 |
| 05:59 | 点选 14:30–16:00，核对后保存，导出本周日历。再看今日简报和网页关注。 | 只写入已确认的日程。其他队员的空闲时间需自行确认。 |
| 06:37 | 复现[检索对照](docs/verification/v1.0.1.md) | 对照同一批题目，查看首位命中和无依据时能否留空。 |

## 技术实现

| 环节 | 实现 |
| --- | --- |
| 交互 | React 19、TypeScript、Vite、Ant Design、GSAP。[竞赛面板](code/frontend/src/ContestAssistant.tsx)展示执行过程，[条件试算](code/frontend/src/contestScenario.ts)在浏览器重算。 |
| 聊天与记忆 | [记忆策略](code/backend/memory_policy.py)识别改口、忘记和本轮不用个人资料的要求。[相关性筛选](code/backend/memory_retrieval.py)从当前库选取仍有效的背景。 |
| 数据与资料 | [FastAPI + SQLite](code/backend/main.py)按空间和库隔离。[附件布局](code/backend/attachment_layout.py)保留页、图号和表格行，[原文检索](code/backend/knowledge.py)先检查权限。 |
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

本版生产构建和 11 项前端测试通过。同一后端环境缺少模型文件时 523 项通过、4 项跳过，装入两个本地模型后 527 项通过。混合题中正确资料排第一的题数从原词匹配的 **12/38** 提升至完整检索的 **38/38**。题目是参与调试的虚构样本，结论仅限检索排序。详见[逐题结果、复现命令与局限](docs/verification/v1.0.1.md)。

## 团队

**智维空间队 · 绵阳城市学院**。队长负责后端、数据与部署，两位队员分别负责产品与 AI 融合、前端与交互体验。
