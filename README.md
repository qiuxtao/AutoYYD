# AutoYYD

基于 Docker 与 Web 控制台的云运动自动化管理项目，支持多用户定时调度、路线组管理、运行日志以及 QQ/Telegram 消息推送。

> 请仅在合法、合规且获得授权的场景中使用本项目。因违反学校、平台或服务条款造成的后果需自行承担。

## 功能概览

- Web 控制台管理账号、路线、任务和系统配置
- 多账号任务组定时运行，支持按星期执行和随机延迟
- 路线组管理，支持保存、预览、重命名和删除路线文件
- 本地运行日志与云端历史记录查看
- 接入QQ开放平台机器人与 Telegram 运行结果推送
- Docker 持久化 `data/` 与 `logs/`，便于部署和备份

## 环境要求

推荐使用 Docker 部署：

- Git
- Docker
- Docker Compose

本地开发运行需要：

- Python 3.12
- pip

## Docker 部署

克隆项目并启动服务：

```bash
git clone https://github.com/qiuxtao/AutoYYD.git
cd AutoYYD
docker compose up -d --build
```

启动后访问：

```text
http://服务器IP:8001
```

如果在本机运行，也可以访问：

```text
http://127.0.0.1:8001
```

默认登录信息：

```text
用户名：admin
密码：admin
```

首次登录后，建议进入「系统设置」修改管理员用户名和密码。

## 本地运行

Windows PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
uvicorn web.app:app --host 0.0.0.0 --port 8000 --reload
```

Linux/macOS：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn web.app:app --host 0.0.0.0 --port 8000 --reload
```

本地运行默认访问：

```text
http://127.0.0.1:8000
```

## 基本使用流程

1. 登录 Web 控制台。
2. 进入「系统设置」，确认管理员账号密码、云运动接口参数、随机化参数和推送配置。
3. 进入「账号管理」，添加云运动账号，选择学校并完成登录校验。
4. 进入「路线组管理」，创建路线组并保存可用路线。
5. 进入「任务组管理」，选择账号、路线组、执行时间、运行星期和随机延迟。
6. 需要立即测试时，可以在任务列表中手动触发运行。
7. 运行结果可在「运行日志」中查看，也可以通过已配置的 QQ/Telegram 推送接收。

## 数据目录

Docker 部署时，以下目录会挂载到宿主机项目目录中：

```text
data/
logs/
```

常见数据位置：

```text
data/yun.db                 SQLite 数据库
data/tasks/                 路线组和路线 JSON 文件
logs/                       系统运行日志
```

备份时优先备份 `data/`，如需保留日志再一并备份 `logs/`。

## 常用命令

查看服务状态：

```bash
docker compose ps
```

查看运行日志：

```bash
docker compose logs -f
```

重启服务：

```bash
docker compose restart
```

停止服务：

```bash
docker compose down
```

更新到最新版本：

```bash
git pull origin main
docker compose up -d --build
```
