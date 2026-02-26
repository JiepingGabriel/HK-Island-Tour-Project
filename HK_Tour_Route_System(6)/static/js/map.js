// static/js/map.js
// 该脚本应在 AMap SDK 之前加载，这样 AMap SDK 的 callback=AMap_Load 时，AMap_Load 已被定义。

// 便于调试：打印注入数据
console.log("[map.js] route data (injected):", window._ROUTE_DATA || {});

function safeParseCoords(maybe) {
    if (!maybe) return null;
    if (Array.isArray(maybe) && maybe.length === 2) return [Number(maybe[0]), Number(maybe[1])];
    return null;
}

// AMap 加载完成后的回调（AMap SDK 将调用这个全局函数）
window.AMap_Load = function() {
    console.log("✅ AMap SDK 已加载，开始初始化地图");

    const routeData = window._ROUTE_DATA || {};
    const startPointStr = routeData.startPointStr || '';
    const endPointStr = routeData.endPointStr || '';
    const locations = Array.isArray(routeData.locations) ? routeData.locations : [];
    const startCoords = safeParseCoords(routeData.startPointCoords);
    const endCoords = safeParseCoords(routeData.endPointCoords);

    const mapContainer = document.getElementById('map-container');
    if (!mapContainer) {
        console.error("❌ map-container DOM 元素不存在，请检查模板 id 是否正确。");
        return;
    }

    // 清除初始加载消息
    mapContainer.innerHTML = '';

    // 创建地图实例
    const map = new AMap.Map('map-container', {
        resizeEnable: true,
        zoom: 14,
        center: startCoords || endCoords || [114.1577, 22.2794] // 若两者都没有，默认中环附近
    });

    // 加载并添加插件（ToolBar, Scale）
    AMap.plugin(['AMap.ToolBar', 'AMap.Scale', 'AMap.Geocoder'], function() {
        try {
            const toolBar = new AMap.ToolBar();
            const scale = new AMap.Scale();
            map.addControl(toolBar);
            map.addControl(scale);
        } catch (e) {
            console.warn("插件添加失败（兼容性问题）:", e);
        }
    });

    // 标记起点/终点（若已知坐标）
    if (startCoords) {
        new AMap.Marker({
            position: startCoords,
            map: map,
            title: startPointStr || '起点'
        });
    }
    if (endCoords) {
        new AMap.Marker({
            position: endCoords,
            map: map,
            title: endPointStr || '终点'
        });
    }

    // 将 locations 转为 waypoints 字符串（lng,lat;lng,lat）
    const waypointsList = (locations || []).map(l => {
        if (l.longitude && l.latitude) return `${Number(l.longitude)},${Number(l.latitude)}`;
        if (l.lng && l.lat) return `${Number(l.lng)},${Number(l.lat)}`;
        return null;
    }).filter(Boolean);

    // 解析地址（若需要）并最终调用后端代理取路线
    const ensureCoordsThenFetch = (sCoords, eCoords) => {
        if (!sCoords || !eCoords) {
            // 如果任意坐标缺失 -> 使用前端 Geocoder 解析地址（香港城市）
            const geocoder = new AMap.Geocoder({ city: '香港' });
            const promises = [
                sCoords ? Promise.resolve({ lng: sCoords[0], lat: sCoords[1] }) :
                          new Promise((res, rej) => geocoder.getLocation(startPointStr, (status, result) => {
                              if (status === 'complete' && result.geocodes.length) res(result.geocodes[0].location);
                              else rej(new Error('起点解析失败'));
                          })),
                eCoords ? Promise.resolve({ lng: eCoords[0], lat: eCoords[1] }) :
                          new Promise((res, rej) => geocoder.getLocation(endPointStr, (status, result) => {
                              if (status === 'complete' && result.geocodes.length) res(result.geocodes[0].location);
                              else rej(new Error('终点解析失败'));
                          }))
            ];
            Promise.all(promises).then(([s, e]) => {
                const sArr = [Number(s.lng), Number(s.lat)];
                const eArr = [Number(e.lng), Number(e.lat)];
                fetchRouteProxyAndDraw(map, sArr, eArr, waypointsList);
            }).catch(err => {
                console.error("地址解析失败:", err);
                const errorDiv = document.createElement('div');
                errorDiv.style.cssText = 'position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);background:rgba(255,255,255,0.95);padding:20px 30px;border-radius:8px;box-shadow:0 2px 12px rgba(0,0,0,0.2);z-index:1000;color:#d32f2f;border-left:4px solid #d32f2f;';
                errorDiv.innerHTML = `<strong>⚠️ </strong>地址解析失败：${err.message}`;
                mapContainer.appendChild(errorDiv);
            });
        } else {
            fetchRouteProxyAndDraw(map, sCoords, eCoords, waypointsList);
        }
    };

    // 调用后端代理并绘制
    function fetchRouteProxyAndDraw(map, sCoords, eCoords, wpList) {
        // 创建加载提示（不破坏地图）
        const loadingDiv = document.createElement('div');
        loadingDiv.id = 'map-loading-overlay';
        loadingDiv.style.cssText = 'position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);background:rgba(255,255,255,0.9);padding:15px 25px;border-radius:8px;box-shadow:0 2px 8px rgba(0,0,0,0.15);z-index:1000;font-style:italic;color:#555;';
        loadingDiv.innerHTML = '🗺️ 正在请求路线...';
        mapContainer.appendChild(loadingDiv);

        const body = {
            origin: `${sCoords[0]},${sCoords[1]}`,
            destination: `${eCoords[0]},${eCoords[1]}`
        };
        if (wpList && wpList.length) body.waypoints = wpList.join(';');

        fetch('/amap_route_proxy', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(body)
        })
        .then(res => res.text())
        .then(txt => {
            let data;
            try { data = JSON.parse(txt); } catch (e) {
                throw new Error("代理返回非 JSON 或解析失败");
            }
            console.log("[map.js] /amap_route_proxy 返回:", data);

            // 详细的数据验证和调试
            console.log("[map.js] 数据验证:");
            console.log("  - data 存在:", !!data);
            console.log("  - data.status:", data?.status);
            console.log("  - data.info:", data?.info);
            console.log("  - data.route 存在:", !!data?.route);
            console.log("  - data.route.paths 存在:", !!data?.route?.paths);
            console.log("  - data.route.paths 长度:", data?.route?.paths?.length);

            // 移除加载提示
            const loadingDiv = document.getElementById('map-loading-overlay');
            if (loadingDiv) loadingDiv.remove();

            if (!data) {
                console.error("[map.js] 未收到响应数据");
                showMapError("错误：未收到高德地图响应数据");
                return;
            }

            if (data.status !== "1") {
                const info = data.info || "未知错误";
                const infocode = data.infocode || "";
                console.error(`[map.js] 高德API错误: ${info} (${infocode})`);
                showMapError(`高德地图错误：${info} (代码: ${infocode})`);
                return;
            }

            if (!data.route || !data.route.paths || data.route.paths.length === 0) {
                console.error("[map.js] 未找到路线数据", data);
                showMapError("错误：未找到路线数据");
                return;
            }

            // 取第一条路径，合并 steps -> polyline
            const pathPts = [];
            const steps = data.route.paths[0].steps || [];
            console.log(`[map.js] 路径包含 ${steps.length} 个步骤`);

            steps.forEach((step, idx) => {
                console.log(`[map.js] 步骤 ${idx + 1}: polyline=${step.polyline ? 'YES' : 'NO'}`);
                if (!step.polyline) return;
                step.polyline.split(';').forEach(seg => {
                    const [lng, lat] = seg.split(',').map(Number);
                    if (!isNaN(lng) && !isNaN(lat)) {
                        pathPts.push([lng, lat]);
                    }
                });
            });

            console.log(`[map.js] 解析到 ${pathPts.length} 个路径点`);

            if (pathPts.length === 0) {
                console.error(`[map.js] 未能解析到路径点，步骤数: ${steps.length}`);
                showMapError(`错误：未能解析到路径点 (步骤数: ${steps.length})`);
                return;
            }

            // 用 AMap.Polyline 绘制
            try {
                const amapPath = pathPts.map(p => new AMap.LngLat(p[0], p[1]));
                const polyline = new AMap.Polyline({
                    path: amapPath,
                    strokeColor: "#0078FF",
                    strokeWeight: 5,
                    strokeOpacity: 0.9,
                    map: map
                });

                console.log("[map.js] ✓ 路线绘制成功");

                // 可选：在起点/终点放 marker（已放）
                map.setFitView([polyline]);
            } catch (err) {
                console.error("[map.js] 绘制路线失败:", err);
                showMapError(`绘制路线失败：${err.message}`);
            }
        })
        .catch(err => {
            console.error("调用 /amap_route_proxy 失败:", err);
            const loadingDiv = document.getElementById('map-loading-overlay');
            if (loadingDiv) loadingDiv.remove();
            showMapError(`调用代理失败：${err.message}`);
        });
    }

    // 辅助函数：显示错误消息（不破坏地图）
    function showMapError(message) {
        const errorDiv = document.createElement('div');
        errorDiv.style.cssText = 'position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);background:rgba(255,255,255,0.95);padding:20px 30px;border-radius:8px;box-shadow:0 2px 12px rgba(0,0,0,0.2);z-index:1000;color:#d32f2f;border-left:4px solid #d32f2f;max-width:80%;';
        errorDiv.innerHTML = `<strong>⚠️ </strong>${message}`;
        mapContainer.appendChild(errorDiv);
    }

    // 启动
    ensureCoordsThenFetch(startCoords, endCoords);
}; // end AMap_Load
