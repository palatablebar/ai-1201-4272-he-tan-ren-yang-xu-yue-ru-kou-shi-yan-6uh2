# 访问配置

Compose 默认只在本机发布端口。示例访问凭据 `shoreadopt-replay-local` 供重放业务样本使用。
其他 HTTP 调用使用 `Authorization: Bearer` 并匹配 `token_sha256`。
上线时通过 `serve --gateway` 指定单独的配置文件，每个账户设置 `actor` 与独立的 SHA-256 摘要。
`publisher` 授权写入台账，`replay` 授权指定业务时间。普通身份用服务时间，不可在请求体换用户。
进程重新启动后才加载新访问配置，业务发布与重新加载凭据彼此独立。
