// --- Push Groups Logic ---

const PUSH_TARGET_CONFIG = {
    group: {
        label: '目标群聊 OpenID',
        placeholder: '填写群聊 group_openid'
    },
    private: {
        label: '目标用户 OpenID',
        placeholder: '填写用户 user_openid'
    },
    tgbot: {
        label: 'Telegram Chat ID',
        placeholder: '个人填数字 ID，群聊填 -100 开头的 ID'
    }
};

// 内存暂存：各类型（QQ 机器人群聊、QQ 机器人私聊、Telegram 机器人）各保留各的目标值，互不覆盖
let targetMemory = {
    group: '',
    private: '',
    tgbot: ''
};
let activePushGroupType = 'group';

/**
 * 暂存当前活动类型的目标输入框值
 */
function saveCurrentTargetToMemory() {
    if (!activePushGroupType) return;
    if (activePushGroupType === 'tgbot') {
        const tgInput = document.getElementById('pg_tg_target');
        if (tgInput) targetMemory.tgbot = tgInput.value.trim();
    } else {
        const qqInput = document.getElementById('pg_qq_target');
        if (qqInput) targetMemory[activePushGroupType] = qqInput.value.trim();
    }
}

/**
 * 根据所选推送类型，动态更新机器人设置中目标标签、占位符并切换设置区块，各类型各保留各的值
 * @param {string} type - 'group' | 'private' | 'tgbot'
 */
function updatePushTargetUI(type) {
    // 切换前先暂存前一个类型的输入值
    saveCurrentTargetToMemory();

    activePushGroupType = type;
    const cfg = PUSH_TARGET_CONFIG[type] || PUSH_TARGET_CONFIG.group;
    const qqTargetLabel = document.getElementById('pg_qq_target_label');
    const qqTargetInput = document.getElementById('pg_qq_target');
    const tgTargetInput = document.getElementById('pg_tg_target');
    const qqSection = document.getElementById('pg_qq_credential_section');
    const tgSection = document.getElementById('pg_tg_credential_section');

    if (type === 'tgbot') {
        if (tgTargetInput) tgTargetInput.value = targetMemory.tgbot || '';
        if (qqSection) qqSection.style.display = 'none';
        if (tgSection) tgSection.style.display = 'block';
    } else {
        if (qqTargetLabel) qqTargetLabel.innerText = cfg.label;
        if (qqTargetInput) {
            qqTargetInput.placeholder = cfg.placeholder;
            qqTargetInput.value = targetMemory[type] || '';
        }
        if (qqSection) qqSection.style.display = 'block';
        if (tgSection) tgSection.style.display = 'none';
    }
}

/**
 * 打开“新增推送组”弹窗并干净初始化
 */
function openAddPushGroup() {
    targetMemory = { group: '', private: '', tgbot: '' };
    activePushGroupType = 'group';

    document.getElementById('pushGroupModalTitle').innerText = '新增消息推送组';
    document.getElementById('pg_id').value = '';
    document.getElementById('pg_name').value = '';
    if (document.getElementById('pg_qq_target')) document.getElementById('pg_qq_target').value = '';
    if (document.getElementById('pg_tg_target')) document.getElementById('pg_tg_target').value = '';

    const ms = ModernSelect.instances.get('pg_notify_type_modern');
    if (ms) {
        ms.setValue('group');
    } else {
        document.getElementById('pg_qq_notify_type').value = 'group';
        updatePushTargetUI('group');
    }

    document.querySelectorAll('.pg-group-user-cb').forEach(cb => {
        cb.checked = false;
    });

    openModal('pushGroupModal');
}

function editPushGroup(id, name, qq, type, userIds) {
    type = type || 'group';
    // 重置暂存，仅将已有目标赋给当前类型，其他类型各自独立留空
    targetMemory = { group: '', private: '', tgbot: '' };
    targetMemory[type] = qq || '';
    activePushGroupType = type;

    document.getElementById('pushGroupModalTitle').innerText = '编辑推送组';
    document.getElementById('pg_id').value = id;
    document.getElementById('pg_name').value = name;
    
    if (type === 'tgbot') {
        if (document.getElementById('pg_tg_target')) document.getElementById('pg_tg_target').value = qq || '';
        if (document.getElementById('pg_qq_target')) document.getElementById('pg_qq_target').value = '';
    } else {
        if (document.getElementById('pg_qq_target')) document.getElementById('pg_qq_target').value = qq || '';
        if (document.getElementById('pg_tg_target')) document.getElementById('pg_tg_target').value = '';
    }

    const ms = ModernSelect.instances.get('pg_notify_type_modern');
    if (ms) {
        ms.setValue(type);
    } else {
        document.getElementById('pg_qq_notify_type').value = type;
        updatePushTargetUI(type);
    }
    
    document.querySelectorAll('.pg-group-user-cb').forEach(cb => {
        cb.checked = userIds && userIds.includes(parseInt(cb.value));
    });

    openModal('pushGroupModal');
}

async function deletePushGroup(id) {
    showConfirmModal('删除推送组', '确定要删除此推送组吗？绑定该组的账号将不再收到推送。', async () => {
        const rs = await fetch(`/api/push_groups/${id}`, { method: 'DELETE' });
        const json = await rs.json();
        if(json.success) location.reload();
        else showToast(json.msg || '删除失败', 'error');
    });
}

async function submitPushGroup(e) {
    e.preventDefault();
    const id = document.getElementById('pg_id').value;
    const notifyType = document.getElementById('pg_qq_notify_type').value;

    saveCurrentTargetToMemory();
    const target = targetMemory[notifyType] || '';

    if (!target) {
        showToast(notifyType === 'tgbot' ? '请填写 Telegram Chat ID' : '请填写目标 OpenID', 'error');
        return;
    }
    
    const checkedUsers = [];
    document.querySelectorAll('.pg-group-user-cb:checked').forEach(cb => {
        checkedUsers.push(parseInt(cb.value));
    });

    const data = {
        name: document.getElementById('pg_name').value.trim(),
        qq_number: target,
        qq_notify_type: notifyType,
        user_ids: checkedUsers,
        qq_bot_app_id: document.getElementById('pg_qq_bot_app_id')?.value?.trim() ?? '',
        qq_bot_app_secret: document.getElementById('pg_qq_bot_app_secret')?.value?.trim() ?? '',
        tg_bot_token: document.getElementById('pg_tg_bot_token')?.value?.trim() ?? '',
        tg_bot_proxy: document.getElementById('pg_tg_bot_proxy')?.value?.trim() ?? ''
    };
    const method = id ? 'PUT' : 'POST';
    const url = id ? `/api/push_groups/${id}` : '/api/push_groups';
    const rs = await fetch(url, {
        method: method,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data)
    });
    const json = await rs.json();
    if (json.success) {
        location.reload();
    } else {
        showToast(json.msg || '保存失败', 'error');
    }
}

async function testPushGroup(target, notifyType) {
    showToast('正在发送测试消息...', 'info');
    try {
        const rs = await fetch('/api/push_groups/test', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ qq_number: target, qq_notify_type: notifyType })
        });
        const json = await rs.json();
        if (json.success) {
            showToast('测试消息发送成功！', 'success');
        } else {
            showToast('发送失败: ' + (json.msg || '未知错误'), 'error');
        }
    } catch (e) {
        showToast('网络异常: ' + e, 'error');
    }
}
