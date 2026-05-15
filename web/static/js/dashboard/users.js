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
                    showAlert(result.message);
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
                    showAlert(result.message);
                }
            } catch (err) {
                showAlert('网络异常: ' + err);
            }
        }

        // Initialize display logic for edit user popups dynamically
        (() => {
            window.toggleUserActive = async function(id, checkbox) {
                const originalState = !checkbox.checked;
                try {
                    const response = await fetch(`/api/users/${id}/toggle_active`, { method: 'POST' });
                    const result = await response.json();
                    if (!result.success) {
                        checkbox.checked = originalState;
                        showAlert('状态切换失败: ' + (result.message || '未知错误'));
                    } else {
                        showToast('账户状态已' + (result.is_active ? '开启' : '关闭'), 'success');
                    }
                } catch (e) {
                    checkbox.checked = originalState;
                    showAlert('网络异常: ' + e);
                }
            };

            window.editUser = async function(id) {
                try {
                    const response = await fetch(`/api/users/${id}`);
                    const user = await response.json();

                    document.getElementById('edit_user_id').value = user.id;
                    document.getElementById('edit_username').value = user.username;
                    document.getElementById('edit_yun_username').value = user.yun_username;
                    document.getElementById('edit_yun_password').value = '';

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

