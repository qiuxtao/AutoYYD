        function toggleAutoRefreshLogs() {
            const isAuto = document.getElementById('autoRefreshLogToggle').checked;
            if (window.logInterval) clearInterval(window.logInterval);
            if (isAuto) {
                window.logInterval = setInterval(() => fetchLogs(false), 2000);
                fetchLogs(true);
            }
        }

        async function fetchLogs(force = false) {
            const contentEl = document.getElementById("logContent");
            if (!contentEl) return;

            // 只有在没有手动选中文本，或者是强制刷新（切换Tab/开关打开）时才更新
            const selection = window.getSelection().toString().trim();
            if (selection && !force) return;

            const wasAtBottom = (contentEl.scrollHeight - contentEl.scrollTop <= contentEl.clientHeight + 10);

            try {
                const response = await fetch('/api/logs/stream');
                const result = await response.json();
                if (result.success) {
                    // 仅当内容实际变化或是强制刷新时才操作 DOM
                    if (contentEl.innerText !== result.data || force) {
                        contentEl.innerText = result.data;
                        if (wasAtBottom) {
                            contentEl.scrollTop = contentEl.scrollHeight;
                        }
                    }
                } else {
                    if (!selection) contentEl.innerText = "日志获取失败: " + result.data;
                }
            } catch (e) {
                if (!selection) contentEl.innerText = "网络通讯异常: " + e;
            }
        }
