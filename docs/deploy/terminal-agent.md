# Nexora Terminal Agent

Terminal Agent 运行在操作员工作站上。v1.0.9 起，Nexora 服务端只支持 Linux/Ubuntu/Docker 部署；Windows 操作员仍可通过浏览器访问远程服务，并在本机运行 Windows Agent。前端通过本机回环地址调用 Agent，并传递一次性短期令牌。Agent 只监听回环地址，不向局域网开放，也不会把交换到的凭据写入日志。

## Windows 工作站

下载 `NexoraTerminalAgent.exe` 后双击运行，默认监听：

```text
http://127.0.0.1:17890
```

打包后的 Agent 不需要 Python、Qt 或 Pillow。若从源码运行或需要注册登录启动任务，可使用 Python 3.10+：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\install-terminal-agent.ps1
```

验证服务：

```powershell
Invoke-WebRequest http://127.0.0.1:17890/health
```

Xshell、PuTTY 等终端程序路径仍在个人设置中配置。个人设置会根据打开浏览器的工作站系统匹配 Agent 下载入口；需要自定义端口时，将 `terminal_agent_url` 设置为 `http://127.0.0.1:<端口>`。

## 本地 SSH 中继

使用支持 SSH 中继的后端和 Terminal Agent 1.3.0 或更高版本。升级 Windows EXE 时先关闭原来的 Agent，再启动新版，并通过 `/health` 确认版本。发布时将 `TERMINAL_AGENT_WINDOWS_URL` 指向匹配的 Windows 安装包。

操作工作台仍一键拉起本地 Xshell、SecureCRT 或其他受支持的客户端。客户端连接 Agent 的临时回环端口，Agent 通过 Nexora 的 HTTPS WebSocket 转发到后端，后端再连接该会话获准的设备和 SSH 端口。远程工作台须使用证书匹配且受工作站信任的 HTTPS 地址；反向代理须转发 `/api/pam/ws/local-terminal` 的 WebSocket 升级请求。

新部署由管理员统一配置工作台 HTTPS 证书、WebSocket 转发和 Agent 下载包。使用企业 CA 时，通过工作站管理统一分发信任。受管 Chrome 和 Edge 可仅给工作台地址下发 `LoopbackNetworkAllowedForUrls` 策略；浏览器未受管时，首次使用可能提示允许该站点访问本机 Agent。[Chrome 企业策略](https://support.google.com/chrome/a/answer/2657289) · [Edge 企业策略](https://learn.microsoft.com/en-us/deployedge/microsoft-edge-policies/loopbacknetworkallowedforurls)

首次使用时，操作员在个人信息中下载并运行 Agent，选择本地终端和程序路径并保存，然后在操作工作台点击「本地 SSH」。Agent 使用浏览器当前的工作台地址，普通工作站无需填写服务器 IP 或配置来源环境变量。

Windows Agent 1.3.1 起，使用 SecureCRT 时每次点击「本地 SSH」都会请求在现有窗口中打开一个独立标签页。第一次连接由 SecureCRT 打开主窗口。

Windows Agent 1.3.2 增加 Xshell 和 MobaXterm 的标签页启动。Xshell 标签名显示目标设备地址，窗口复用遵循 Xshell 的单窗口设置。Windows Agent 1.3.3 起，MobaXterm 在设备主机密钥已知且本机可用 `sshpass` 时自动使用会话密码。首次连接时，由 SSH 交互处理主机密钥确认和认证。各标签页通过各自的临时回环端口连接。

设备看到的是 Nexora 后端的实际出站源地址。配置交换机来源白名单前，先分别用 Web SSH 和本地 SSH 登录并核对设备上的在线会话来源。PAM 记录本地中继的连接生命周期；SSH 加密内容由终端客户端和设备处理，平台没有这类会话的命令录屏。首次使用图形终端通过回环端口连接时，终端可能提示确认设备主机密钥。

## Ubuntu 工作站

```bash
chmod +x scripts/install-terminal-agent.sh
./scripts/install-terminal-agent.sh
```

Ubuntu/Linux 工作站不需要配置 Windows 客户端路径，安装并运行对应脚本即可。Windows 工作站继续使用上面的 EXE Agent 和本机终端客户端。

## Docker / Ubuntu 服务端

后端服务端不需要运行 Terminal Agent。每台需要 SSH 或 Web PAM 的操作员工作站都要运行自己的 Agent。前端调用：

```text
POST http://127.0.0.1:17890/v1/terminal/relay
POST http://127.0.0.1:17890/v1/web/launch
```

生产环境建议限制前端来源并开启回调 TLS 校验：

```text
NEXORA_AGENT_ALLOWED_ORIGINS=https://netops.example.com,http://192.168.56.1:5150
NEXORA_AGENT_TLS_VERIFY=1
```

Agent 始终只绑定 `127.0.0.1`、`localhost` 或 `::1`，不能直接暴露到管理网。

服务端不需要把 Windows Agent 打进 Linux 镜像。Windows 浏览器访问服务端时，API 会从配置的 release URL 流式返回本机 Agent；内部部署可改成企业内网地址：

```text
TERMINAL_AGENT_WINDOWS_URL=https://downloads.example.com/NexoraTerminalAgent.exe
```

留空时，后端默认从公开 Gitee 发行版（`https://gitee.com/leerbon/nexora/releases/download/terminal-agent-v<版本>/NexoraTerminalAgent.exe`）下载与其版本匹配的 Windows Agent；升级 `WINDOWS_AGENT_VERSION` 时请同步上传对应版本的 `NexoraTerminalAgent.exe` 至 Gitee 发行版。个人设置按工作站的操作系统提供下载，Windows 显示 EXE，Ubuntu/Linux 显示安装脚本。

## Web PAM（HTTP/HTTPS 设备页面）

Web PAM 与 SSH 是两类独立会话。用户选择资产中配置好的 HTTP/HTTPS 入口后，后端创建一次性 PAM 会话；Agent 调用工作站已安装的系统浏览器打开目标 URL。

如果检测到 Edge、Chrome、Brave 等 Chromium 浏览器，Agent 会使用临时 profile 打开独立 app 窗口；否则回退到系统默认浏览器。Nexora 不接收、不自动填写设备账号密码，用户直接在设备页面手工输入。

如需指定浏览器可执行文件，可在工作站设置 `NEXORA_BROWSER_PATH`；Agent 会用该进程跟踪窗口生命周期。

使用流程：

1. 在资产管理中只维护 Web 入口：设备管理 IP、`HTTP` 或 `HTTPS`、实际服务端口，以及相对路径（通常为 `/`）。例如 `192.168.56.11 + HTTPS + 443 + /login` 会生成 `https://192.168.56.11:443/login`。
2. 进入“操作工作台 → WEB”，选择 HTTP 或 HTTPS 入口，再选择普通用户/特权用户发起 PAM 会话。资产管理页不提供 Web 登录按钮。
3. Agent 调用系统浏览器打开 URL，用户手工操作设备页面；关闭浏览器窗口后会话结束。

Windows 下 Agent 大约每两秒采集一次浏览器窗口，结束时上传 PNG 帧 ZIP 供 PAM 审计下载，单个录屏最多 50MB。若当前平台无法采集窗口，网页登录仍可用，但录屏状态为 `not_started`。系统默认浏览器回退模式可能保留地址栏和复制能力，本轻量方案不保证屏蔽这些控件。

不需要额外 Web 运行时。旧命令中的 `-InstallWebRuntime` PowerShell 开关和 `NEXORA_INSTALL_WEB_RUNTIME=1` 环境变量仍可传入，但现在只是兼容性空操作，不会安装 PySide6/Pillow。

确认 `/health` 返回的 `capabilities` 包含 `web_access`；只返回 `terminal` 的旧 Agent 需要升级后才能发起 Web PAM。
