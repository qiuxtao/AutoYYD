        // --- Push Groups Logic ---
        function editPushGroup(id, name, qq, type, userIds) {
            document.getElementById('pushGroupModalTitle').innerText = '编辑推送组';
            document.getElementById('pg_id').value = id;
            document.getElementById('pg_name').value = name;
            document.getElementById('pg_qq_number').value = qq;
            
            const ms = ModernSelect.instances.get('pg_notify_type_modern');
            if (ms) ms.setValue(type);
            else document.getElementById('pg_qq_notify_type').value = type;
            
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
            
            const checkedUsers = [];
            document.querySelectorAll('.pg-group-user-cb:checked').forEach(cb => {
                checkedUsers.push(parseInt(cb.value));
            });

            const data = {
                name: document.getElementById('pg_name').value,
                qq_number: document.getElementById('pg_qq_number').value,
                qq_notify_type: document.getElementById('pg_qq_notify_type').value,
                user_ids: checkedUsers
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
