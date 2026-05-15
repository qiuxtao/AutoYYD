        async function previewRoute(groupName, filename) {
            const modal = ensureMapModal();

            document.getElementById('mapPreviewTitle').innerText = filename + " 轨迹预览中...";
            modal.classList.add('active');

            // 路线组预览不需要导入按钮
            const importBtn = document.getElementById('importInPreviewBtn');
            if (importBtn) importBtn.style.display = 'none';
            setDriftPreviewAvailability(false);

            try {
                const res = await fetch(`/api/route_groups/${encodeURIComponent(groupName)}/${encodeURIComponent(filename)}`);
                const result = await res.json();

                document.getElementById('mapPreviewTitle').innerText = filename + " (路线概览)";

                if (result.success && result.data && result.data.data && result.data.data.pointsList) {
                    const points = result.data.data.pointsList;
                    if (points.length === 0) {
                        showAlert("该文件中没有有效的坐标点 (pointsList = 0)");
                        return;
                    }

                    let latLngs = parsePointsToLatLngs(points);
                    setPreviewBaseRoute(latLngs, true);
                } else {
                    showAlert("路线解析失败，内部数据格式无 pointsList。");
                }
            } catch (e) {
                showAlert("拉取报错: " + e);
            }
        }

        // --- Shared Map Preview Helpers ---
        let mapInstance = null;
        let polylineLayer = null;
        let previewCompareLine = null;
        let previewOriginalLatLngs = [];
        let previewDriftLatLngs = [];
        let previewDriftEnabled = false;

        function ensureMapModal() {
            let modal = document.getElementById('mapPreviewModal');
            if (!modal) {
                const modalHtml = `
                <div class="modal-overlay" id="mapPreviewModal" style="z-index: 200;">
                    <div class="modal-box" style="max-width: 800px; height: 80vh; display:flex; flex-direction:column; padding: 20px;">
                        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom: 12px;">
                            <h2 class="panel-title" id="mapPreviewTitle">路线预览</h2>
                            <div style="display:flex; gap: 12px; align-items: center;">
                                <button class="btn btn-secondary btn-sm" id="driftPreviewBtn" onclick="toggleDriftPreview()" style="display:none; padding:4px 10px; font-size:12px;">模拟偏移</button>
                                <button class="btn btn-secondary btn-sm" id="driftRerollBtn" onclick="rerollDriftPreview()" style="display:none; padding:4px 10px; font-size:12px;">重抽一次</button>
                                <button class="btn btn-secondary btn-sm" id="animPlayBtn" onclick="toggleAnimation()" style="display:none; padding:4px 10px; font-size:12px;">▶ 轨迹动画</button>
                                <button class="btn btn-secondary btn-sm" id="importInPreviewBtn" style="display:none;">导出至路线组</button>
                                <button type="button" onclick="closeMapPreview()" style="display:flex;align-items:center;justify-content:center;width:28px;height:28px;border-radius:50%;background:rgba(255,255,255,0.08);color:var(--danger);cursor:pointer;transition:all 0.2s;flex-shrink:0;border:none;">
                                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>
                                </button>
                            </div>
                        </div>
                        <div id="mapRenderArea" style="flex:1; width: 100%; border-radius: 12px; border: 1px solid var(--glass-border); background: rgba(0,0,0,0.2);"></div>
                    </div>
                </div>`;
                document.body.insertAdjacentHTML('beforeend', modalHtml);
                modal = document.getElementById('mapPreviewModal');
            }
            return modal;
        }

        const GCJ02_PI = 3.1415926535897932384626;
        const GCJ02_A = 6378245.0;
        const GCJ02_EE = 0.00669342162296594323;

        function transformLat(x, y) {
            let ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * Math.sqrt(Math.abs(x));
            ret += (20.0 * Math.sin(6.0 * x * GCJ02_PI) + 20.0 * Math.sin(2.0 * x * GCJ02_PI)) * 2.0 / 3.0;
            ret += (20.0 * Math.sin(y * GCJ02_PI) + 40.0 * Math.sin(y / 3.0 * GCJ02_PI)) * 2.0 / 3.0;
            ret += (160.0 * Math.sin(y / 12.0 * GCJ02_PI) + 320 * Math.sin(y * GCJ02_PI / 30.0)) * 2.0 / 3.0;
            return ret;
        }

        function transformLng(x, y) {
            let ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * Math.sqrt(Math.abs(x));
            ret += (20.0 * Math.sin(6.0 * x * GCJ02_PI) + 20.0 * Math.sin(2.0 * x * GCJ02_PI)) * 2.0 / 3.0;
            ret += (20.0 * Math.sin(x * GCJ02_PI) + 40.0 * Math.sin(x / 3.0 * GCJ02_PI)) * 2.0 / 3.0;
            ret += (150.0 * Math.sin(x / 12.0 * GCJ02_PI) + 300.0 * Math.sin(x / 30.0 * GCJ02_PI)) * 2.0 / 3.0;
            return ret;
        }

        function gcj02towgs84(lng, lat) {
            let dlat = transformLat(lng - 105.0, lat - 35.0);
            let dlng = transformLng(lng - 105.0, lat - 35.0);
            let radlat = lat / 180.0 * GCJ02_PI;
            let magic = Math.sin(radlat);
            magic = 1 - GCJ02_EE * magic * magic;
            let sqrtmagic = Math.sqrt(magic);
            dlat = (dlat * 180.0) / ((GCJ02_A * (1 - GCJ02_EE)) / (magic * sqrtmagic) * GCJ02_PI);
            dlng = (dlng * 180.0) / (GCJ02_A / sqrtmagic * Math.cos(radlat) * GCJ02_PI);
            let mglat = lat + dlat;
            let mglng = lng + dlng;
            return [lng * 2 - mglng, lat * 2 - mglat];
        }

        function parsePointsToLatLngs(pointsList) {
            let latLngs = [];
            pointsList.forEach(pt => {
                const coords = pt.point ? pt.point.split(',') : [];
                if (coords.length === 2) {
                    let wgs84Coords = gcj02towgs84(parseFloat(coords[0]), parseFloat(coords[1]));
                    latLngs.push([wgs84Coords[1], wgs84Coords[0]]);
                }
            });
            return latLngs;
        }

        const PREVIEW_METERS_PER_DEGREE_LAT = 111320.0;

        function getPreviewDriftMeters() {
            const input = document.querySelector('[name="run_coord_drift_meters"]');
            const value = parseFloat(input?.value);
            if (!Number.isFinite(value) || value < 0) return 3;
            return Math.min(value, 15);
        }

        function previewMetersPerDegreeLng(lat) {
            return Math.max(1e-6, PREVIEW_METERS_PER_DEGREE_LAT * Math.cos(lat * Math.PI / 180));
        }

        function previewSmoothRandomOffsets(count, radiusMeters) {
            if (count <= 0) return [];
            if (radiusMeters <= 0) return new Array(count).fill(0);
            if (count === 1) return [(Math.random() * 2 - 1) * radiusMeters];

            const anchorCount = Math.max(4, Math.min(18, Math.floor(count / 8) + 2));
            const anchors = Array.from({ length: anchorCount }, () => (Math.random() * 2 - 1) * radiusMeters);
            anchors[0] *= 0.35;
            anchors[anchorCount - 1] *= 0.35;

            return Array.from({ length: count }, (_, index) => {
                const position = index / (count - 1) * (anchorCount - 1);
                const left = Math.floor(position);
                const right = Math.min(left + 1, anchorCount - 1);
                const localT = position - left;
                const smoothT = (1 - Math.cos(localT * Math.PI)) / 2;
                return anchors[left] * (1 - smoothT) + anchors[right] * smoothT;
            });
        }

        function previewRouteNormal(latLngs, index) {
            const prevIndex = Math.max(0, index - 1);
            const nextIndex = Math.min(latLngs.length - 1, index + 1);
            const [prevLat, prevLng] = latLngs[prevIndex];
            const [nextLat, nextLng] = latLngs[nextIndex];
            const [lat] = latLngs[index];
            const dx = (nextLng - prevLng) * previewMetersPerDegreeLng(lat);
            const dy = (nextLat - prevLat) * PREVIEW_METERS_PER_DEGREE_LAT;
            const length = Math.hypot(dx, dy);
            if (length <= 1e-9) return [0, 0];
            return [-dy / length, dx / length];
        }

        function createPreviewDriftLatLngs(latLngs, radiusMeters) {
            if (!latLngs || latLngs.length < 2) return latLngs || [];
            const offsets = previewSmoothRandomOffsets(latLngs.length, radiusMeters);
            return latLngs.map(([lat, lng], index) => {
                const [normalX, normalY] = previewRouteNormal(latLngs, index);
                return [
                    lat + (normalY * offsets[index]) / PREVIEW_METERS_PER_DEGREE_LAT,
                    lng + (normalX * offsets[index]) / previewMetersPerDegreeLng(lat)
                ];
            });
        }

        function setDriftPreviewAvailability(available) {
            const toggleBtn = document.getElementById('driftPreviewBtn');
            const rerollBtn = document.getElementById('driftRerollBtn');
            previewDriftEnabled = false;
            previewDriftLatLngs = [];
            if (toggleBtn) {
                toggleBtn.style.display = available ? 'inline-flex' : 'none';
                toggleBtn.innerText = '模拟偏移';
            }
            if (rerollBtn) rerollBtn.style.display = 'none';
        }

        function setPreviewBaseRoute(latLngs, allowDrift) {
            if (!latLngs || latLngs.length === 0) {
                setDriftPreviewAvailability(false);
                showAlert('没有可用于预览的有效坐标点');
                return;
            }
            previewOriginalLatLngs = latLngs.slice();
            setDriftPreviewAvailability(Boolean(allowDrift && latLngs.length > 1));
            initMapAndDraw(latLngs);
        }

        function toggleDriftPreview() {
            if (!previewOriginalLatLngs.length) return;
            const toggleBtn = document.getElementById('driftPreviewBtn');
            const rerollBtn = document.getElementById('driftRerollBtn');

            if (!previewDriftEnabled) {
                previewDriftLatLngs = createPreviewDriftLatLngs(previewOriginalLatLngs, getPreviewDriftMeters());
                previewDriftEnabled = true;
                if (toggleBtn) toggleBtn.innerText = '显示原始';
                if (rerollBtn) rerollBtn.style.display = 'inline-flex';
                initMapAndDraw(previewDriftLatLngs, previewOriginalLatLngs);
            } else {
                previewDriftEnabled = false;
                if (toggleBtn) toggleBtn.innerText = '模拟偏移';
                if (rerollBtn) rerollBtn.style.display = 'none';
                initMapAndDraw(previewOriginalLatLngs);
            }
        }

        function rerollDriftPreview() {
            if (!previewOriginalLatLngs.length || !previewDriftEnabled) return;
            previewDriftLatLngs = createPreviewDriftLatLngs(previewOriginalLatLngs, getPreviewDriftMeters());
            initMapAndDraw(previewDriftLatLngs, previewOriginalLatLngs);
        }

        function initMapAndDraw(latLngs, compareLatLngs = null) {
            if (!mapInstance) {
                setTimeout(() => {
                    mapInstance = L.map('mapRenderArea');
                    L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
                        attribution: 'Tiles &copy; Esri',
                        maxZoom: 19
                    }).addTo(mapInstance);
                    drawLine(latLngs, compareLatLngs);
                }, 50);
            } else {
                setTimeout(() => {
                    mapInstance.invalidateSize();
                    drawLine(latLngs, compareLatLngs);
                }, 50);
            }
        }

        // --- Track Animation System ---
        let animGhostLine = null;
        let animLine = null;
        let animMarker = null;
        let animStartMarker = null;
        let animEndMarker = null;
        let animFrameId = null;
        let animAllPoints = [];
        let animPlaying = false;
        let animPaused = false;
        let animStartTime = null;
        let animPausedAt = 0;

        function clearAnimation() {
            if (animFrameId) { cancelAnimationFrame(animFrameId); animFrameId = null; }
            [animGhostLine, animLine, animMarker, animStartMarker, animEndMarker, polylineLayer, previewCompareLine].forEach(layer => {
                if (layer && mapInstance) mapInstance.removeLayer(layer);
            });
            animGhostLine = animLine = animMarker = animStartMarker = animEndMarker = polylineLayer = previewCompareLine = null;
            animPlaying = false;
            animPaused = false;
            animStartTime = null;
            animPausedAt = 0;
        }

        function drawLine(latLngs, compareLatLngs = null) {
            clearAnimation();
            animAllPoints = latLngs;

            if (compareLatLngs && compareLatLngs.length > 1) {
                previewCompareLine = L.polyline(compareLatLngs, {
                    color: '#ffffff', weight: 3, opacity: 0.5, dashArray: '4,7'
                }).addTo(mapInstance);
            }

            // 幽灵轨迹：完整路线的淡色虚线
            animGhostLine = L.polyline(latLngs, {
                color: '#ffffff', weight: 2, opacity: 0.2, dashArray: '6,8'
            }).addTo(mapInstance);

            // 起点标记（绿色）
            animStartMarker = L.circleMarker(latLngs[0], {
                radius: 7, color: '#fff', fillColor: '#22c55e', fillOpacity: 1, weight: 2
            }).addTo(mapInstance);

            // 终点标记（红色）
            animEndMarker = L.circleMarker(latLngs[latLngs.length - 1], {
                radius: 7, color: '#fff', fillColor: '#ef4444', fillOpacity: 1, weight: 2
            }).addTo(mapInstance);

            const bounds = animGhostLine.getBounds();
            if (previewCompareLine) bounds.extend(previewCompareLine.getBounds());
            mapInstance.fitBounds(bounds, { padding: [30, 30] });

            const btn = document.getElementById('animPlayBtn');
            if (btn) { btn.style.display = 'inline-flex'; btn.innerHTML = '⏸ 暂停'; }

            // 自动开始动画
            animPausedAt = 0;
            startTrackAnimation();
        }

        function startTrackAnimation() {
            animPlaying = true;
            animPaused = false;
            animStartTime = null;

            if (animLine) mapInstance.removeLayer(animLine);
            animLine = L.polyline([animAllPoints[0]], {
                color: '#3b82f6', weight: 4.5, opacity: 0.95
            }).addTo(mapInstance);

            if (animMarker) mapInstance.removeLayer(animMarker);
            animMarker = L.circleMarker(animAllPoints[0], {
                radius: 6, color: '#fff', fillColor: '#facc15', fillOpacity: 1, weight: 2
            }).addTo(mapInstance);

            animFrameId = requestAnimationFrame(animateFrame);
        }

        function animateFrame(timestamp) {
            if (!animPlaying || animPaused) return;
            if (!animStartTime) animStartTime = timestamp - (animPausedAt * 6000);

            const elapsed = timestamp - animStartTime;
            const totalDuration = 6000;
            const progress = Math.min(elapsed / totalDuration, 1);
            const targetIndex = Math.floor(progress * (animAllPoints.length - 1));

            animLine.setLatLngs(animAllPoints.slice(0, targetIndex + 1));
            animMarker.setLatLng(animAllPoints[targetIndex]);

            if (progress < 1) {
                animFrameId = requestAnimationFrame(animateFrame);
            } else {
                // 动画结束：显示完整实线并清除跑步者标记
                animPlaying = false;
                animPausedAt = 0;
                if (animMarker) { mapInstance.removeLayer(animMarker); animMarker = null; }
                if (animGhostLine) { mapInstance.removeLayer(animGhostLine); animGhostLine = null; }
                if (animLine) { mapInstance.removeLayer(animLine); animLine = null; }
                polylineLayer = L.polyline(animAllPoints, { color: '#ef4444', weight: 4, opacity: 0.8 }).addTo(mapInstance);
                const btn = document.getElementById('animPlayBtn');
                if (btn) btn.innerHTML = '🔄 重播';
            }
        }

        function toggleAnimation() {
            if (!animAllPoints || animAllPoints.length === 0) return;
            const btn = document.getElementById('animPlayBtn');

            if (animPlaying && !animPaused) {
                // 暂停
                animPaused = true;
                animPlaying = false;
                if (animFrameId) { cancelAnimationFrame(animFrameId); animFrameId = null; }
                const elapsed = performance.now() - animStartTime;
                animPausedAt = Math.min(elapsed / 6000, 1);
                if (btn) btn.innerHTML = '▶ 继续';
            } else if (animPaused) {
                // 继续
                animPlaying = true;
                animPaused = false;
                animStartTime = null;
                animFrameId = requestAnimationFrame(animateFrame);
                if (btn) btn.innerHTML = '⏸ 暂停';
            } else {
                // 重播
                if (polylineLayer) { mapInstance.removeLayer(polylineLayer); polylineLayer = null; }
                animGhostLine = L.polyline(animAllPoints, {
                    color: '#ffffff', weight: 2, opacity: 0.2, dashArray: '6,8'
                }).addTo(mapInstance);
                animPausedAt = 0;
                if (btn) btn.innerHTML = '⏸ 暂停';
                startTrackAnimation();
            }
        }

        function closeMapPreview() {
            const modal = document.getElementById('mapPreviewModal');
            if (modal) modal.classList.remove('active');
            clearAnimation();
        }

