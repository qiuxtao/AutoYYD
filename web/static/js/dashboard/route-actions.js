        async function deleteRouteGroup(groupName) {
            showConfirmModal('确认删除组', `确定要彻底删除整个 ${groupName} 路线组吗？此操作将物理删除文件夹内所有文件，且不可恢复！`, async () => {
                try {
                    const res = await fetch(`/api/route_groups/${encodeURIComponent(groupName)}`, { method: 'DELETE' });
                    const result = await res.json();
                    if (result.success) {
                        loadRouteGroups();
                    } else {
                        showAlert("删除失败: " + result.message);
                    }
                } catch (e) {
                    showAlert("网络异常: " + e);
                }
            });
        }

        async function deleteRouteFile(groupName, filename) {
            showConfirmModal('确认删除', `确定要从 ${groupName} 路线组中删除 ${filename} 吗？此操作不可恢复。`, async () => {
                try {
                    const res = await fetch(`/api/route_groups/${encodeURIComponent(groupName)}/${encodeURIComponent(filename)}`, { method: 'DELETE' });
                    const result = await res.json();
                    if (result.success) {
                        reloadGroupViewAfterOperation(groupName);
                    } else {
                        showAlert("删除失败: " + result.message);
                    }
                } catch (e) {
                    showAlert("网络异常: " + e);
                }
            });
        }
