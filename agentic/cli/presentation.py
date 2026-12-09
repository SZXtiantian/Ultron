"""Evidence-based terminal replies; formatting never executes SDK calls."""

ERRORS = {
    'approval_denied': '本次动作未获批准，后续步骤已停止。',
    'motion_disabled': '当前配置禁止真实运动。',
    'camera_dependencies': 'ROS 拍照环境缺少所需依赖，请检查配置的 Python 环境。',
    'camera_timeout': '没有收到新鲜的相机图像，请检查相机及图像话题。',
    'controller_conflict': '检测到其他舵机控制发布者，本次流程已停止。',
    'motion_feedback': '舵机反馈未达到要求，后续步骤已停止。已下发的指令不一定已撤销。',
    'motion_fault': '此前运动发生故障，需要检查硬件，暂不能继续。',
    'llm_not_configured': '尚未配置模型名称或 API 密钥。',
    'llm_transport': '模型请求失败，请检查网络和模型服务配置。',
    'kernel_unavailable': '无法连接 Agentic Kernel，请检查是否已启动。',
    'busy': '另一个任务正在执行，请等待其结束。',
    'not_initialized': '没有找到部署配置，请检查 --root 指定的目录。',
    'policy': '生成的任务脚本不符合允许的调用或语法规则，未执行该脚本。',
    'block_not_found': '没有检测到符合条件的木块，本次流程已停止。',
    'ros_service': '所需 ROS 服务不可用、拒绝请求或未在期限内响应，本次流程已停止。',
}


def error_reply(error):
    code = error.get('code', 'unknown')
    text = '任务未完成：' + ERRORS.get(code, error.get('message') or '发生未知错误。') + f'（{code}）'
    if code=='ros_service' and error.get('message'):
        text += '\n详情：' + error['message']
    return text


def describe(value):
    if isinstance(value, dict):
        if 'clarification' in value:
            return str(value['clarification'])
        if value.get('status') == 'grip_sequence_completed':
            prefix = '模拟夹持流程已完成。' if value.get('simulated') else '夹爪闭合动作序列已完成。'
            return prefix + '这不代表已确认抓住木块，请检查木块是否实际被夹起；未执行抬升或放置。'
        if value.get('image_available') is True and value.get('image_path'):
            return '照片已拍摄，保存于：\n' + str(value['image_path'])
        if value.get('simulated') and value.get('image_available') is False:
            return '当前使用模拟相机，只返回合成信息，没有生成真实照片。'
        if {'platform','machine','python'} <= value.keys():
            return f"主机系统为 {value['platform']}，CPU 架构为 {value['machine']}，Python 版本为 {value['python']}。"
        if value.get('backend') == 'ros' and 'nodes' in value:
            names = [str(node[0]) for node in value['nodes']]
            return '发现以下 ROS 节点：' + ('、'.join(names) if names else '本次发现窗口内没有发现其他节点') + '。节点发现不代表设备健康。'
        if value.get('backend') == 'mock':
            return '当前使用模拟机器人。' + (f"模拟位置为 {value['position_m']} 米。" if 'position_m' in value else '')
        if 'text' in value and isinstance(value['text'],str):
            return value['text']
        if 'content' in value and isinstance(value['content'],str):
            return value['content']
        if not value:
            return '任务已执行，没有返回额外信息。'
        return '\n'.join(f'{key}：{describe(item)}' for key,item in list(value.items())[:20])
    if isinstance(value, list):
        return '；'.join(describe(item) for item in value[:20]) if value else '无'
    if value is True:
        return '是'
    if value is False:
        return '否'
    if value is None:
        return '无'
    return str(value)


def reply(report, *, root=None):
    if isinstance(report, dict):
        kind=report.get('kind')
        if kind=='session_list':
            return 'ID · 名称\n'+'\n'.join((r['id'] if r['id']=='default' else r['id'][:8])+' · '+r['title'] for r in report['sessions'])
        if kind in ('session_created','session_deleted','session_stopped'):
            label={'session_created':'已创建会话','session_deleted':'已删除会话','session_stopped':'已停止会话'}[kind]
            return label+'：'+report['title']+' ('+report['id']+')'+('；任务记录和照片保留。' if kind=='session_deleted' else '')
        if kind=='task_list':return '\n'.join(r['id']+' · '+r['state'] for r in report['tasks']) or '暂无任务。'
        if kind=='app_list':return '\n'.join(r['id']+' · '+r['description'] for r in report['apps'])

        if report.get('kind')=='app_config':
            lines=['App '+report['app_id']+' 的有效配置：']
            for key,value in report['values'].items():
                source='用户覆盖' if report['sources'][key]=='user' else '应用默认'
                lines.append(f'{key} = {value}（{source}）')
            if not report['values']:lines.append('此 App 没有持久配置项。')
            return '\n'.join(lines)
        if report.get('ok') is False:
            return error_reply(report.get('error') or {})
        if report.get('mode') == 'plan' and report.get('ok'):
            path = str(root / 'var/tasks' / report['task_id'] / 'policy.py') if root is not None else report['task_id']
            return '任务脚本已生成并通过校验，尚未执行。\n脚本：' + path
        if 'task_id' in report and 'result' in report:
            text = describe(report['result'])
            if isinstance(report['result'],dict) and report['result'].get('simulated') and not text.startswith(('模拟','当前使用模拟')):
                text = '以下为模拟结果，不代表真实硬件执行：\n' + text
            return text
        if report.get('closed'):
            return '已退出对话。'
        if report.get('stopping'):
            return '已请求停止 Agentic Kernel；这不会自动撤销已下发的硬件指令。'
        if report.get('ready'):
            return f"Agentic Kernel 已就绪，后端为 {report['backend']}，进程号为 {report['pid']}。"
        if 'root' in report and 'backend' in report:
            return f"部署目录已初始化：{report['root']}。当前后端为 {report['backend']}。"
    if isinstance(report,list):
        return '当前可用能力：\n' + '\n'.join(f"- {item['name']}：{item['description']}" for item in report)
    return describe(report)


def approval_reply(approval):
    lines = ['需要确认一次真实硬件动作：',str(approval.get('summary','执行运动'))]
    if 'joint_id' in approval:
        lines.append(f"舵机 {approval['joint_id']}：脉冲增量 {approval['delta_pulse']:+d}")
    if 'opening' in approval:
        lines.append(f"夹爪目标开口：{approval['opening']}（0 闭合 / 1 张开）")
    if approval.get('target_position_m') is not None:
        lines.append('目标坐标（米）：' + '、'.join(str(v) for v in approval['target_position_m']))
    if approval.get('servo_pulses'):
        lines.append('舵机目标脉冲：' + '，'.join(f'{key} 号={value}' for key,value in approval['servo_pulses'].items()))
    if approval.get('duration_s') is not None:
        lines.append(f"动作时间：{approval['duration_s']} 秒。")
    if approval.get('note'):
        lines.append(str(approval['note']))
    # Preserve unknown motion parameters even without a custom summary.
    if approval.get('parameters'):
        lines.append(describe(approval['parameters']))
    return '\n'.join(lines)
