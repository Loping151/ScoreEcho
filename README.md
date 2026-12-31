### 小维OCR识别声骸并评分

如需启用主插件联动，请在核心插件目录依次执行 `git clone https://github.com/Loping151/core_kuro.git` 和 `git clone https://github.com/Loping151/XutheringWavesUID.git`，已安装的仓库跳过，完成后重启核心。

> 建议先安装 `XutheringWavesUID` 主插件再装本插件。本插件软依赖于 XutheringWavesUID（资源文件、别名表、`分析登录` 国际服登录命令、自动 UID 同步等都依赖它）；主插件未装时本插件仍可独立运行，但部分功能会缺失或退化为占位提示。

需要在控制台填写`xwtoken`，群里直接戳我就行：QQ 群 1104111054 或 [Discord](https://discord.gg/7yzQKRMYTM)（选择开发者身份验证），入群问题都是 [这里](https://github.com/Loping151/XutheringWavesUID/tree/main/assets) 的 md 文件名，不带拓展名

api二次开发要求：上传图片大小不能超过1mb每张，速率不得超过10fps。主要是为了支持引用回复，或者直接修改

在线使用：[https://scoreecho.loping151.site/](https://scoreecho.loping151.site/)，注意web具有较高的数量限制。如果你一定要直接用web api也可以来用我的代理池（

### 分析功能说明：

支持国际服用户和不愿意登录的用户使用面板功能。绑定、储存等功能，但具体配置需要手动设置（共鸣链等）。安装后发送 `ww分析帮助`。

可以替换敌人等级、抗性和防御档位：单次用 `ww分析爱弥斯 换敌人 100级 20抗性 三档防御`，固定下来用 `ww分析设置爱弥斯信息 敌人 100级 20抗性 三档防御`。不写则为 90 级、10 抗、角色默认防御档。

面板会连同原图一起保存，之后换了配置直接发 `ww分析弗洛洛` 就能重算，不用重新发图。每张面板约多占 1MB。

![image.png](examples/fx0.png)

![image.png](examples/fx1.png)

### 评分功能：合法指令说明

[前缀：如ww] 评分 [角色名] [4c/3c/1c（可选，不覆盖）] [第一主词条（可选，覆盖）]，如 `ww评分想嗦4c爆伤`

[前缀：如ww] [角色名] [4c/3c/1c（必须，但不覆盖）] [第一主词条（可选，覆盖）]，如 `ww卡提4c` 或 `ww卡提评分4c爆伤`

[前缀：如ww] [角色名] 评分，如 `ww卡提评分`

- **触发词**：评分/查分，或直接 xx几c
- **角色名**：可用别名（使用小维的别名表），未匹配上则使用一个默认角色，一般是当前up（需要我想起来改）
- **cost数**：只需要4，3，1即可，4c/c4/4C/C4都是合法的表达，如果图中有主词条将尝试自动识别
- **主词条**：当OCR结果中没有主词条的时候才有效，默认暴击。必须是合法的主词条。指定主词条时必须指定cost数。

支持繁体和英文。支持多图，支持部分同一图中有多个声骸的情况，见下方例子。如希望开发其他框架插件，**请添加我为collabotor**。

**自定义权重**：指令里带上 [www.loping151.site](https://www.loping151.site) 的权重 ID 即按该权重评分，如 `ww评分椿4c cw_xxxxxxxx`、`ww椿评分cw_xxxxxxxx`、`ww分析椿 cw_xxxxxxxx`。不带 ID 时沿用 XutheringWavesUID 里的设置（群权重 > 当前 UID 的个人设置/订阅），都没有则用内置模板。

**语言**：如果英文输入但不希望得到英文结果，需要修改endpoint为 /score_zh。类似的，如果总是希望结果为英文，则可以将endpoint改为 /score_en

命令中任意位置带有zh和en也可以切换语言，前提是符合你写的插件的正则

### 按钮

核心配置 `SendButtonsPlatform` 里启用的平台，结果下面会带按钮：存到我的面板、我的面板、Language。通过 `onebot:discord` 接入的 Discord 还有换角色和改配置，点了弹输入框填。

- 截图保留一天，按钮靠指令末尾的编号找回原图，如 `ww评分椿 #a1b2c3`；过期了重新发图。
- 已有分数不同的面板时先不覆盖，按钮上写着新旧分数，点了才换。没启用按钮的平台还是直接覆盖。

### 绘图模板配置

控制台配置项 `templates` 可指定评分图随机模板池，类型为列表字符串。可选值：

- `all`：使用全部模板随机，留空或包含 `all` 时也按全部模板随机
- `ribbon`
- `porcelain`
- `midnight`
- `scoreband`
- `legacy_dark`

示例：填写 `["porcelain", "legacy_dark"]` 时，只会在这两个模板中随机。

![score_templates.png](examples/score_templates.png)

### 引用支持

需要修改适配器，但十分容易。以nb onebotv11为例：

```python
    # onebot
    elif bot.adapter.get_name() == 'OneBot V11':
        from nonebot.adapters.onebot.v11.event import (
            GroupMessageEvent,
            PrivateMessageEvent,
        )

        if isinstance(ev, GroupMessageEvent) or isinstance(
            ev, PrivateMessageEvent
        ):
            messages = ev.original_message
            msg_id = str(ev.message_id)
            if ev.sender.role == 'owner':
                pm = 2
            elif ev.sender.role == 'admin':
                pm = 3

            sender = ev.sender.dict(exclude_none=True)
            sender['avatar'] = f'http://q1.qlogo.cn/g?b=qq&nk={user_id}&s=640'

            if isinstance(ev, GroupMessageEvent):
                user_type = 'group'
                group_id = str(ev.group_id)
            else:
                user_type = 'direct'
                
+           if hasattr(ev, 'reply') and ev.reply:
+               for seg in ev.reply.message:
+                   if seg.type == 'image' and seg.data:
+                       message.append(Message('image', seg.data['url']))
        else:
            logger.debug('[gsuid] 不支持该 onebotv11 事件...')
            return
```

### 其他实现逻辑说明

当仅没有第二主词条时（如小程序）将尝试补齐第二主词条。当没有主词条时将尝试补齐两条主词条，但建议手动。不要求副词条达到5条，但词条不足时可能识别不全，因为主词条数值只允许为25级的值，如爆伤：44%。如希望评分为开完的声骸，应仅截图副词条部分。

评分更新模板依赖小维自身wwuid的更新。反正一般会及时。

### 本插件用例
**覆盖小程序/discord/游戏内截图/拍屏大师**

展示多图合并

![image.png](examples/example.png)

小程序1，已尝试多个小程序均可识别

![image.png](examples/example2.png)

繁体discord+斜拍，以及配合TodayEcho插件使用例

![image.png](examples/example3.png)

未调谐的声骸

![image.png](examples/example4.png)

分辨率仅100p的图片，使用门锁拍摄，由byd岸宝提供

![image.png](examples/example5.png)

支持wwuid面板直接重新评分，支持游戏内声骸对比页面的双评分

![image.png](examples/example6.png)

支持较多复杂多声骸场景。算法含有自动聚类，以下场景并非针对性适配，有时可以支持一些预料之外的场景。

![image.png](examples/example7.png)
![image.png](examples/example8.png)
![image.png](examples/example9.png)

添加了语言识别，但是仅针对了DISCORD页面，不知道和游戏里是不是一样的，不玩了懒得上号看

![image.png](examples/example10-1.png)
![image.png](examples/example10-2.png)

本插件初版用时30min，何尝不是一种竞速。

后端已经支持了绝大部分情况的适配，此后大概率不会进行再次更新。
