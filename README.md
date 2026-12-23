# 栖语 · v0.9.7

**把问过的事、存过的资料和接下来要做的事连起来。** 栖语是一款面向校园生活的个人 AI 助手。用户选择当前记忆库，决定哪些信息可以参与回答，并能沿着引用回到原文、改正记忆或撤回授权。

传智杯 Web 国赛 · 绵阳城市学院 · 智维空间

[技术文档 · 16 页 PDF](docs/栖语-技术文档-v0.9.7.pdf) · [操作与部署指南](docs/项目指南.md) · [验证记录](docs/verification/v0.9.7.md) · [虚构示例](docs/examples/)

## 从一份比赛通知开始

“报名什么时候结束，作品又要哪天交？”这两个时间可能在不同页，第二页甚至只有一张扫描图。

1. 先在同一记忆库的「个人知识库 → 我的资料」上传[晨光杯设计竞赛](docs/examples/晨光杯设计竞赛.pdf)和[飞鱼杯编程竞赛](docs/examples/飞鱼杯编程竞赛.pdf)。
2. 选择「在此库里聊天」，关闭联网，问「晨光杯设计竞赛还有几天截止？」。展开「个人资料来源」，报名和作品提交分别在第 1、2 页。
3. 进入「资料对比」，选中两份 PDF，点击「开始对比」。点晨光杯的提交时间，核对第 2 页高亮处，再点「排入日程」查找空档。确认后才会写入日程。

![虚构通知的作品提交时间高亮在第 2 页，右下角可以排入日程](docs/verification/source-page.png)

上述路径可在具备中文文字识别能力的本机上完成，无需模型密钥。自由对话、模型复核和联网检索需要单独配置相应服务，可能产生费用。示例日期均为虚构，剩余天数随当日日期变化。

也可以上传[同页图文证书](docs/examples/同页图文证书.pdf)，对照“实验楼”和图片里的“校级一等奖”是否同时出现在识别结果中。

## 在 Windows 上运行

已验证的环境为 Python 3.14、Node.js 24 和 Edge。下列命令在 PowerShell 中运行。

```powershell
git clone https://github.com/HaoTianNiuBi/QiYu.git qiyu
Set-Location qiyu
py -3.14 -m venv code/backend/.venv
.\code\backend\.venv\Scripts\python.exe -m pip install -r code/backend/requirements.lock.txt
npm.cmd --prefix code/frontend ci
.\启动Demo.cmd
```

打开 [本地首页](http://127.0.0.1:5173/)，可在[后端健康检查](http://127.0.0.1:8765/api/health)核对版本。启动脚本会检查端口。需要模型时，按[后端配置模板](code/backend/.env.example)在服务端设置 `DEEPSEEK_API_KEY`。本地开发端口仅供本机使用。

## 系统如何工作

| 环节 | 实现与源码 |
| --- | --- |
| 用户选择上下文 | React 19、TypeScript、Vite、Ant Design 和 GSAP。由[页面入口](code/frontend/src/App.tsx)管理对话、当前库和功能入口。 |
| 查询长期记忆 | FastAPI 与 SQLite 按空间和库读取[有效记忆](code/backend/memory_retrieval.py)、学校设置与[附件片段](code/backend/knowledge.py)，先核对权限。 |
| 识别与回答 | [PDF 逐页提取](code/backend/pdf_extract.py)同时处理文字层和可见图片。校名和部分日期可直接核对。开放问题由 [DeepSeek 接口](code/backend/deepseek_provider.py)结合相关片段作答。 |
| 核对与安排 | [资料对比](code/backend/knowledge_compare.py)保留原文位置。[日程草稿](code/backend/agenda_drafts.py)和[排程](code/backend/agenda.py)分开处理预览、确认与冲突校验。 |
| 持续跟进 | [今日简报](code/backend/daily_brief.py)汇总本库信息。[网页关注](code/backend/page_watch.py)展示公开网页的变动，由用户决定下一步。 |

用户还可以查找资料、查看知识图谱，切换共情、分析、挑战或自动模式，并通过记忆台账对照来源。当前检索以词项匹配为主，弱相关转述、多份更正公告仍可能漏检。关键时间请核对原文件。

## 构建与测试

在仓库根目录执行，后端测试使用临时数据并隔离模型配置。

```powershell
npm.cmd --prefix code/frontend run build
node code/frontend/scripts/test-calendar.mjs
Push-Location code/backend
.\.venv\Scripts\python.exe -m pytest -q
Pop-Location
```

v0.9.7 的生产构建通过，后端测试 289 项、日历导出测试 3 项通过。桌面浏览器与手机尺寸模拟另核对了三份虚构通知的 6 个时间和来源。这轮没有调用付费大模型。样本、操作步骤与局限见[验证记录](docs/verification/v0.9.7.md)。

## 团队

**智维空间** · 绵阳城市学院。队长负责后端、数据与部署，两位队员分别负责产品与 AI 融合、前端与交互体验。
