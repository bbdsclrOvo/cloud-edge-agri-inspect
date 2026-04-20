"""
AI 农业专家分析模块
优先对接 DeepSeek API（兼容 OpenAI SDK 格式），无 API 时使用 fallback
"""
import datetime
import httpx
from config import AI_API_KEY, AI_API_BASE, AI_MODEL
from database import get_recent_for_ai


def build_prompt(data: dict) -> str:
    """将传感器+检测数据拼接为提示词"""
    sensors = data.get("sensors", [])
    detections = data.get("detections", [])

    prompt = "你是一位资深的草莓种植专家，请根据以下最近采集的温室环境数据和病害检测结果，给出专业的诊断分析和种植建议。\n\n"

    if sensors:
        prompt += "## 环境数据（最近记录）\n"
        for s in sensors[:5]:
            prompt += f"- 时间: {s.get('created_at', '?')} | 温度: {s.get('temperature', 0):.1f}°C | 湿度: {s.get('humidity', 0):.1f}% | 光照: {s.get('light', 0):.0f} Lux | CO2: {s.get('co2', 0):.0f} ppm\n"

    if detections:
        prompt += "\n## 病害检测结果\n"
        has_disease = False
        for d in detections[:5]:
            if d.get("disease_count", 0) > 0:
                has_disease = True
                prompt += f"- 时间: {d.get('time', '?')} | 病害: {d.get('result', '未知')} | 数量: {d['disease_count']} | 置信度: {d.get('conf', '?')} | 成熟度: {d.get('maturity', '?')}\n"
        if not has_disease:
            prompt += "- 最近未检测到病害\n"

    prompt += "\n请从以下几个方面给出分析：\n1. 环境评估：温湿度、光照、CO2是否在草莓适宜范围内\n2. 病害风险：当前环境条件是否容易诱发病害\n3. 种植建议：具体的调控措施和注意事项\n\n请用简洁明了的中文回答，控制在300字以内。"
    return prompt


async def analyze() -> dict:
    """调用 AI API 生成分析报告，失败时返回 fallback"""
    data = get_recent_for_ai(10)
    prompt = build_prompt(data)
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if AI_API_KEY:
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    f"{AI_API_BASE}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {AI_API_KEY}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": AI_MODEL,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": 800,
                        "temperature": 0.7
                    }
                )
                if resp.status_code == 200:
                    result = resp.json()
                    report = result["choices"][0]["message"]["content"]
                    return {"report": report, "timestamp": timestamp}
        except Exception as e:
            print(f"AI API 调用失败: {e}，使用 fallback")

    report = generate_fallback(data)
    return {"report": report, "timestamp": timestamp}


def generate_fallback(data: dict) -> str:
    """基于规则的 fallback 分析报告"""
    sensors = data.get("sensors", [])
    detections = data.get("detections", [])

    lines = ["草莓温室环境诊断报告", ""]

    if sensors:
        s = sensors[0]
        temp = s.get("temperature", 0)
        humi = s.get("humidity", 0)
        light = s.get("light", 0)
        co2 = s.get("co2", 0)

        lines.append("【环境评估】")
        if 18 <= temp <= 28:
            lines.append(f"  温度 {temp:.1f}°C — 处于适宜范围")
        elif temp < 18:
            lines.append(f"  温度 {temp:.1f}°C — 偏低，建议适当增温")
        else:
            lines.append(f"  温度 {temp:.1f}°C — 偏高，注意通风降温")

        if 50 <= humi <= 75:
            lines.append(f"  湿度 {humi:.1f}% — 处于适宜范围")
        elif humi > 75:
            lines.append(f"  湿度 {humi:.1f}% — 偏高，易诱发灰霉病，需加强通风")
        else:
            lines.append(f"  湿度 {humi:.1f}% — 偏低，建议适当补水")

        if 8000 <= light <= 40000:
            lines.append(f"  光照 {light:.0f} Lux — 适宜")
        elif light < 8000:
            lines.append(f"  光照 {light:.0f} Lux — 光照不足，建议补光")
        else:
            lines.append(f"  光照 {light:.0f} Lux — 光照过强，适当遮阳")

        if 350 <= co2 <= 800:
            lines.append(f"  CO2 {co2:.0f} ppm — 适宜")
        else:
            lines.append(f"  CO2 {co2:.0f} ppm — 偏离最优范围，建议调节")
    else:
        lines.append("暂无环境数据，无法评估。")

    lines.append("")

    disease_found = [d for d in detections if d.get("disease_count", 0) > 0]
    lines.append("【病害分析】")
    if disease_found:
        diseases = {}
        for d in disease_found:
            name = d.get("result", "未知")
            diseases[name] = diseases.get(name, 0) + d["disease_count"]
        for name, count in diseases.items():
            lines.append(f"  发现 {name} {count} 处 — 建议及时处理")
        lines.append("")
        lines.append("【防治建议】")
        lines.append("  1. 立即清除发病部位，减少菌源扩散")
        lines.append("  2. 加强通风，降低棚内湿度至 60% 以下")
        lines.append("  3. 适当增加植株间距，改善光照条件")
        lines.append("  4. 必要时使用生物制剂进行防治")
    else:
        lines.append("  最近未检测到病害，植株状态良好")
        lines.append("")
        lines.append("【日常建议】")
        lines.append("  1. 保持温度 18-28°C，湿度 50-75%")
        lines.append("  2. 定期通风换气，每日 2-3 次")
        lines.append("  3. 关注天气变化，阴雨天注意防病")

    return "\n".join(lines)
