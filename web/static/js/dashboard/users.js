        async function submitAddUser(e) {
            e.preventDefault();
            const form = e.target;
            const formData = new FormData(form);
            try {
                const res = await fetch('/users/add', {
                    method: 'POST',
                    body: formData
                });
                const result = await res.json();
                if (result.success) {
                    location.reload();
                } else {
                    showAlert(result.message || result.detail?.[0]?.msg || '保存失败');
                }
            } catch (err) {
                showAlert('网络异常: ' + err);
            }
        }

        async function submitEditUser(e) {
            e.preventDefault();
            const form = e.target;
            const formData = new FormData(form);
            try {
                const res = await fetch('/users/edit', {
                    method: 'POST',
                    body: formData
                });
                const result = await res.json();
                if (result.success) {
                    location.reload();
                } else {
                    showAlert(result.message || result.detail?.[0]?.msg || '保存失败');
                }
            } catch (err) {
                showAlert('网络异常: ' + err);
            }
        }

        // Initialize display logic for edit user popups dynamically
        (() => {

            window.editUser = async function(id) {
                try {
                    const response = await fetch(`/api/users/${id}`);
                    const user = await response.json();

                    document.getElementById('edit_user_id').value = user.id;
                    document.getElementById('edit_username').value = user.username;
                    document.getElementById('edit_yun_username').value = user.yun_username;
                    document.getElementById('edit_yun_credential').value = '';
                    document.getElementById('edit_daily_run_limit').value = user.daily_run_limit ?? 0;
                    const sharedLimit = document.getElementById('edit_daily_run_limit_shared');
                    sharedLimit.hidden = !user.effective_daily_run_limit || user.effective_daily_run_limit === user.daily_run_limit;
                    sharedLimit.textContent = sharedLimit.hidden ? '' : `同一云运动账号的实际生效上限为 ${user.effective_daily_run_limit} 次。`;

                    const ms = typeof ModernSelect !== 'undefined' && ModernSelect.instances ? ModernSelect.instances.get('edit_school_select_modern') : null;
                    if (ms) {
                        ms.setValue(user.school_id || '');
                    } else {
                        document.getElementById('edit_school_id').value = user.school_id || '';
                    }

                    openModal('editUserModal');
                } catch (error) {
                    showAlert('获取用户信息失败: ' + error);
                }
            };
        })();

