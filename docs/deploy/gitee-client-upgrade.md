# Nexora 客户服务器升级手册

适用于已经从 GitHub 安装 Nexora、现在要从 Gitee 拉取后续更新的 **Linux Docker Compose 服务器**。第一次切换在原部署目录执行 `update`，沿用原来的 Docker 项目、数据库卷和部署配置。

| 项目 | 值 |
| --- | --- |
| 发布仓库 | [leerbon/nexora](https://gitee.com/leerbon/nexora/) |
| 发布分支 | `main` |
| 客户服务器 SSH 地址 | `git@gitee-nexora:leerbon/nexora.git` |
| 示例部署目录 | `/data/nexora-automation`，按现场实际路径调整 |

## 1. 确认执行账号和部署目录

使用平时运行升级的 Linux 账号。以下 SSH 配置中的 `~/.ssh` 属于这个账号。如果平时用 `root` 升级，对应目录就是 `/root/.ssh`。

```bash
whoami
cd /data/nexora-automation
git remote get-url origin
git status --short --untracked-files=no
docker compose version
```

如果 Git 显示已跟踪文件有本地改动，先备份并确认怎么保留，再继续。部署脚本同步版本时会将已跟踪文件更新为发布仓库的内容。建议在维护窗口执行，构建或重启容器期间可能短暂中断服务。

## 2. 生成并登记只读部署公钥

每台客户服务器执行一次。已有该密钥时，命令会直接显示对应公钥。

```bash
install -d -m 700 ~/.ssh
if [ ! -e ~/.ssh/gitee_nexora ] && [ ! -e ~/.ssh/gitee_nexora.pub ]; then
    ssh-keygen -t ed25519 -N '' -f ~/.ssh/gitee_nexora -C "nexora-$(hostname)"
fi
cat ~/.ssh/gitee_nexora.pub
```

将 `cat` 输出的完整一行交给发布方。仓库管理员打开 [Gitee 仓库](https://gitee.com/leerbon/nexora/) 的 **管理 → 部署公钥管理 → 添加公钥**，用客户名和服务器名作为标题，粘贴公钥并保存为只读部署公钥。私钥 `~/.ssh/gitee_nexora` 保留在服务器上。不同服务器可以用相同的文件名和 SSH 配置，每台服务器独立生成密钥。 [Gitee 部署公钥说明](https://help.gitee.com/repository/ssh-key/generate-and-add-ssh-public-key)

## 3. 配置 SSH 并验证访问

编辑 `~/.ssh/config`，加入下面这段。已有 `Host gitee-nexora` 时编辑原来的配置块。若配置有通配的 `Host *`，将这段放在它前面。

```sshconfig
Host gitee-nexora
    HostName gitee.com
    User git
    IdentityFile ~/.ssh/gitee_nexora
    IdentitiesOnly yes
    StrictHostKeyChecking yes
```

`gitee-nexora` 是本机 SSH 别名，可以在所有客户服务器上使用同一个名称。配置权限并进行首次连接：

```bash
chmod 600 ~/.ssh/config ~/.ssh/gitee_nexora
ssh -T -o StrictHostKeyChecking=ask -o HostKeyAlgorithms=ssh-ed25519 gitee-nexora
```

首次提示确认主机时，核对 ED25519 指纹 `SHA256:+ULzij2u99B9eWYFTw1Q4ErYG/aepHLbu96PAUCoV88`，一致后输入 `yes`。使用部署公钥时，出现 `Anonymous (DeployKey)` 和 `does not provide shell access` 属于正常结果。用下面的 Git 命令确认该密钥有权读取这个仓库。 [Gitee 官方主机指纹](https://help.gitee.com/account/gitees-ssh-key-fingerprints)

```bash
repo='git@gitee-nexora:leerbon/nexora.git'
GIT_SSH_COMMAND='ssh -o BatchMode=yes' \
  git ls-remote --exit-code "$repo" refs/heads/main
```

看到一行提交 SHA 和 `refs/heads/main` 后继续。如果没有结果，先处理认证或网络错误。

## 4. 首次切换并升级

在原部署目录执行以下命令。第一次显式传入 `NETOPS_RELEASE_REPO`，旧版脚本就会从 Gitee 取代码。脚本先备份部署配置及数据库，再切换 `origin`、同步发布代码，并按需重建和启动服务。默认备份保存在部署目录旁的 `netops-release-backups` 中。

```bash
cd /data/nexora-automation
repo='git@gitee-nexora:leerbon/nexora.git'

GIT_SSH_COMMAND='ssh -o BatchMode=yes' \
  git ls-remote --exit-code "$repo" refs/heads/main &&
  NETOPS_RELEASE_REPO="$repo" GIT_SSH_COMMAND='ssh -o BatchMode=yes' \
    bash scripts/deploy-docker.sh update
```

直接运行这条升级命令即可。让脚本负责更新本地代码，才能根据更新前后的版本判断是否需要重建。

## 5. 确认升级结果

```bash
git remote get-url origin
git rev-parse HEAD
git ls-remote --exit-code origin refs/heads/main
docker compose ps
```

- `origin` 应显示 `git@gitee-nexora:leerbon/nexora.git`。
- 本地 `HEAD` 应等于 Gitee 的 `main`。如果检查时 Gitee 又发布了版本，以本次升级日志里记录的目标版本为准。
- 检查容器状态，并用原来的业务地址登录 Nexora 验证。

## 6. 后续日常升级

新版脚本沿用已切换的 `origin`。以后在原目录执行：

```bash
cd /data/nexora-automation
bash scripts/deploy-docker.sh update
```

如果定时任务运行的是另存的旧版脚本，把任务改为调用部署目录里的新版脚本，或在该任务环境中设置 `NETOPS_RELEASE_REPO=git@gitee-nexora:leerbon/nexora.git`。任务需使用已配置 SSH 密钥的同一 Linux 账号。

## 常见问题

| 现象 | 处理方法 |
| --- | --- |
| `Could not resolve hostname gitee-nexora` | 确认执行账号、`~/.ssh/config` 路径及别名拼写。用 `ssh -G gitee-nexora` 检查 `hostname` 是否为 `gitee.com`。 |
| `Host key verification failed` | 以升级账号执行第 3 步的首次连接，核对官方指纹。遇到已登记的指纹变化时，先核实原因。 |
| `Permission denied (publickey)` | 确认 `IdentityFile` 指向本机私钥，并确认对应的 `.pub` 已添加到目标仓库的部署公钥管理。 |
| SSH 认证成功，但 `ls-remote` 失败 | 确认部署公钥登记在 `leerbon/nexora`，地址拼写正确，且仓库已有 `main`。 |
| 备份失败 | 检查脚本报错、磁盘空间、数据库和 Compose 容器状态，修复后重试。 |
| Git 提交已更新，但构建或启动曾失败 | 先修复构建或启动错误，再执行 `bash scripts/deploy-docker.sh update --force`，让同一版本重新构建并启动。 |
| 定时升级仍访问 GitHub | 检查定时任务运行的脚本路径、执行用户和 `NETOPS_RELEASE_REPO` 配置。 |

补充说明见 [Docker Compose 部署](docker.md)。
