import time
import re
import pandas as pd
import os
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright
from datetime import datetime, timedelta
from urllib.parse import urlencode

# ---------- 配置 ----------
REQUEST_TIMEOUT = 30
BASE_SEARCH_URL = "https://search.ccgp.gov.cn/bxsearch"

# 公告类型映射（用于清晰展示）
BID_TYPE_MAP = {
    '1': '公开招标公告', '2': '询价公告', '3': '竞争性谈判公告',
    '4': '单一来源公告', '5': '资格预审公告', '6': '邀请招标公告',
    '7': '中标公告', '8': '更正公告', '9': '其他公告',
    '10': '竞争性磋商公告', '11': '成交公告', '12': '终止公告'
}


def fetch_search_page_with_playwright(url):
    """使用 Playwright 获取搜索结果页面 HTML"""
    with sync_playwright() as p:
        # 使用系统 Chrome 浏览器，提高反爬能力
        browser = p.chromium.launch(
            headless=False,  # 改为False便于调试，调试完成可改回True
            channel="chrome",
            args=['--disable-blink-features=AutomationControlled']
        )
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        )
        page = context.new_page()
        try:
            print(f"正在访问: {url[:100]}...")
            page.goto(url, timeout=REQUEST_TIMEOUT * 1000, wait_until="networkidle")
            # 等待结果列表加载 - 使用更通用的选择器
            page.wait_for_selector('ul.vT-srch-result-list-bid', timeout=15000)
            # 额外等待确保内容加载完成
            time.sleep(2)
            html = page.content()
            return html
        except Exception as e:
            print(f"Playwright 请求失败 {url}: {e}")
            return None
        finally:
            browser.close()


def fetch_detail_page_with_playwright(url):
    """获取公告详情页 HTML"""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, channel="chrome")  # 改为False便于调试
        context = browser.new_context(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
        page = context.new_page()
        try:
            page.goto(url, timeout=REQUEST_TIMEOUT * 1000, wait_until="networkidle")
            # 等待主要内容区域加载
            page.wait_for_selector('body', timeout=10000)
            time.sleep(1)
            html = page.content()
            return html
        except Exception as e:
            print(f"获取详情页失败 {url}: {e}")
            return None
        finally:
            browser.close()


def parse_search_results(html):
    """解析搜索结果页面，提取所有公告的链接、标题和基本信息"""
    soup = BeautifulSoup(html, 'html.parser')
    results = []

    # 直接查找所有li标签（在ul.vT-srch-result-list-bid下）
    items = soup.select('ul.vT-srch-result-list-bid > li')

    if not items:
        # 备用选择器：查找所有包含公告信息的li
        items = soup.select('li')
        # 过滤掉没有链接的li
        items = [item for item in items if item.find('a')]

    print(f"找到 {len(items)} 个公告项")

    for item in items:
        # 提取标题和链接
        title_tag = item.find('a')
        if not title_tag:
            continue

        link = title_tag.get('href')
        if link:
            # 处理相对链接
            if link.startswith('//'):
                link = 'https:' + link
            elif link.startswith('/'):
                link = f"https://search.ccgp.gov.cn{link}"

        title = title_tag.get_text(strip=True)
        # 移除HTML标签中的font颜色标记
        title = re.sub(r'<font[^>]*>', '', title)
        title = re.sub(r'</font>', '', title)

        # 获取整个li的文本内容
        full_text = item.get_text(separator='|', strip=True)

        # 提取发布日期 - 匹配格式: 2026.06.06 15:58:11
        date_match = re.search(r'(\d{4}\.\d{2}\.\d{2})\s+\d{2}:\d{2}:\d{2}', full_text)
        if date_match:
            publish_date = date_match.group(1).replace('.', '-')
        else:
            # 尝试匹配没有时间的日期格式
            date_match = re.search(r'(\d{4}\.\d{2}\.\d{2})', full_text)
            publish_date = date_match.group(1).replace('.', '-') if date_match else ""

        # 提取公告类型 - 从strong标签中获取
        bid_type = ""
        strong_tag = item.find('strong')
        if strong_tag:
            bid_type = strong_tag.get_text(strip=True)

        # 如果strong中没有，尝试从文本中匹配
        if not bid_type:
            for key, name in BID_TYPE_MAP.items():
                if name in full_text:
                    bid_type = name
                    break

        # 提取地区信息 - 通常在|符号后面
        zone = ""
        # 查找"| 地区"的模式
        zone_pattern = r'\|\s*([^|]+?)\s*(?:\||$)'
        zones = re.findall(zone_pattern, full_text)
        if zones and len(zones) > 1:
            # 地区通常在倒数第二个或第三个位置
            for z in zones:
                if z in ['北京', '天津', '上海', '重庆', '河北', '山西', '辽宁', '吉林', '黑龙江',
                         '江苏', '浙江', '安徽', '福建', '江西', '山东', '河南', '湖北', '湖南',
                         '广东', '海南', '四川', '贵州', '云南', '陕西', '甘肃', '青海', '台湾',
                         '内蒙古', '广西', '西藏', '宁夏', '新疆', '香港', '澳门', '宁波', '厦门',
                         '青岛', '深圳', '大连', '新疆生产建设兵团']:
                    zone = z
                    break

        # 提取采购人和代理机构（从span中的文本）
        purchaser = ""
        agent = ""
        span_text = ""
        span_tag = item.find('span')
        if span_tag:
            span_text = span_tag.get_text()
            # 提取采购人
            purchaser_match = re.search(r'采购人[：:]\s*([^|]+)', span_text)
            if purchaser_match:
                purchaser = purchaser_match.group(1).strip()
            # 提取代理机构
            agent_match = re.search(r'代理机构[：:]\s*([^|]+)', span_text)
            if agent_match:
                agent = agent_match.group(1).strip()

        if title and link:
            result_item = {
                "标题": title,
                "链接": link,
                "发布日期": publish_date,
                "公告类型": bid_type,
                "地区": zone,
                "采购人": purchaser,
                "代理机构": agent
            }
            results.append(result_item)
            print(f"  解析到: {title[:50]}... ({bid_type}, {publish_date})")

    return results


def parse_announcement_detail(html, url):
    """解析公告详情页，提取核心正文内容"""
    soup = BeautifulSoup(html, 'html.parser')

    # 尝试多个可能的主内容区域选择器
    content_selectors = [
        '.main', '.content', '#content', '.article', '.detail-content',
        'div[class*="content"]', 'div[class*="detail"]', '.vT-main',
        '.vT_z', '.mainContent', '#main'
    ]

    body_text = ""
    for selector in content_selectors:
        content_div = soup.select_one(selector)
        if content_div:
            # 移除脚本和样式
            for script in content_div(['script', 'style']):
                script.decompose()
            body_text = content_div.get_text(strip=True)
            if len(body_text) > 200:
                break

    # 如果上面没找到，则尝试提取所有段落
    if not body_text or len(body_text) < 100:
        paragraphs = soup.find_all('p')
        if paragraphs:
            body_text = "\n\n".join(p.get_text(strip=True) for p in paragraphs if len(p.get_text(strip=True)) > 20)

    # 如果还找不到，尝试获取body内容
    if not body_text or len(body_text) < 100:
        body_tag = soup.find('body')
        if body_tag:
            for script in body_tag(['script', 'style']):
                script.decompose()
            body_text = body_tag.get_text(strip=True)

    # 清理正文：移除多余空白和可能的乱码
    if body_text:
        body_text = re.sub(r'\s+', ' ', body_text).strip()
        body_text = re.sub(r'〔.*?〕', '', body_text)
        # 限制长度
        if len(body_text) > 5000:
            body_text = body_text[:5000] + "...(内容过长，已截断)"

    return {
        "正文内容": body_text if body_text else "",
        "详情页链接": url
    }


def build_search_url(keyword, start_date, end_date, page_index=1):
    """构建搜索URL"""
    # 将日期格式从 YYYY:MM:DD 转换为 YYYY-MM-DD
    start_date_formatted = start_date.replace(':', '-')
    end_date_formatted = end_date.replace(':', '-')

    params = {
        'searchtype': 1,
        'page_index': page_index,
        'bidSort': 0,
        'buyerName': '',
        'projectId': '',
        'pinMu': 0,
        'bidType': 0,
        'dbselect': 'bidx',
        'kw': keyword,
        'start_time': start_date_formatted,
        'end_time': end_date_formatted,
        'timeType': 2,
        'displayZone': '全部',
        'zoneId': '',
        'pppStatus': 0,
        'agentName': ''
    }
    return f"{BASE_SEARCH_URL}?{urlencode(params)}"


def main():
    print("=" * 50)
    print("中国政府采购网（CCGP）采购公告爬虫")
    print("=" * 50)

    # 用户输入
    keyword = input("请输入要搜索的关键词（例如 碳排放）：").strip()
    if not keyword:
        keyword = "碳排放"

    # 日期范围：默认近7天
    today = datetime.now().strftime('%Y:%m:%d')
    default_end = today
    default_start = (datetime.now() - timedelta(days=7)).strftime('%Y:%m:%d')
    print(f"\n日期范围格式：年:月:日 (例如 2026:05:30)")
    start_date = input(f"请输入开始日期（默认 {default_start}）：").strip()
    if not start_date:
        start_date = default_start
    end_date = input(f"请输入结束日期（默认 {default_end}）：").strip()
    if not end_date:
        end_date = default_end

    try:
        max_pages = int(input("请输入要爬取的页数（默认 1 页，每页约20条）：").strip() or "1")
    except:
        max_pages = 1

    print(f"\n🔍 正在搜索关键词 '{keyword}'，日期范围 {start_date} 至 {end_date}...")

    all_announcements = []
    # 爬取多页
    for page_num in range(1, max_pages + 1):
        search_url = build_search_url(keyword, start_date, end_date, page_num)
        print(f"\n正在获取第 {page_num} 页...")

        html = fetch_search_page_with_playwright(search_url)
        if not html:
            print(f"  ❌ 第 {page_num} 页获取失败，停止爬取")
            break

        # 保存HTML用于调试（可选）
        # with open(f'debug_page_{page_num}.html', 'w', encoding='utf-8') as f:
        #     f.write(html)

        page_results = parse_search_results(html)
        if not page_results:
            print(f"  ⚠️ 第 {page_num} 页没有找到公告，可能已到最后一页")
            break

        print(f"  ✅ 成功解析 {len(page_results)} 条公告")
        all_announcements.extend(page_results)
        time.sleep(2)  # 礼貌等待

    if not all_announcements:
        print("❌ 没有找到任何公告。")
        input("按回车键退出...")
        return

    print(f"\n📊 共找到 {len(all_announcements)} 条公告，开始获取详情...")

    # 获取每条公告的详情
    detailed_results = []
    for idx, item in enumerate(all_announcements, 1):
        print(f"\n📄 [{idx}/{len(all_announcements)}] {item['标题'][:50]}...")
        detail_html = fetch_detail_page_with_playwright(item['链接'])
        if detail_html:
            detail = parse_announcement_detail(detail_html, item['链接'])
            # 合并信息
            full_record = {
                "标题": item['标题'],
                "公告类型": item['公告类型'],
                "发布日期": item['发布日期'],
                "地区": item['地区'],
                "采购人": item.get('采购人', ''),
                "代理机构": item.get('代理机构', ''),
                "公告链接": item['链接'],
                "正文内容": detail.get('正文内容', ''),
                "搜索关键词": keyword,
                "来源网站": "ccgp.gov.cn"
            }
            detailed_results.append(full_record)
            print(f"  ✅ 正文长度: {len(detail.get('正文内容', ''))} 字符")
        else:
            print(f"  ❌ 详情页获取失败，跳过")
        time.sleep(1)

    # 保存结果
    if detailed_results:
        df = pd.DataFrame(detailed_results)
        # 调整列顺序
        column_order = ["标题", "公告类型", "发布日期", "地区", "采购人", "代理机构", "公告链接", "正文内容",
                        "搜索关键词", "来源网站"]
        df = df[[col for col in column_order if col in df.columns]]

        # 生成文件名
        safe_keyword = re.sub(r'[\\/*?:"<>|]', "", keyword)
        filename = f"ccgp_results_{safe_keyword}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"

        counter = 1
        original = filename
        while os.path.exists(filename):
            name, ext = os.path.splitext(original)
            filename = f"{name}_{counter}{ext}"
            counter += 1

        # 保存前先清理一下正文内容，确保不包含非法字符
        for record in detailed_results:
            if record['正文内容']:
                # 移除可能影响Excel的非法字符
                record['正文内容'] = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', record['正文内容'])

        df.to_excel(filename, index=False, engine='openpyxl')
        print(f"\n💾 成功！保存 {len(detailed_results)} 条结果到 {filename}")

        # 显示统计信息
        print(f"\n📊 统计信息:")
        print(f"  - 总公告数: {len(detailed_results)}")
        print(f"  - 有正文内容: {sum(1 for r in detailed_results if r['正文内容'] and len(r['正文内容']) > 100)}")
        print(f"  - 公告类型分布:")
        type_counts = df['公告类型'].value_counts()
        for type_name, count in type_counts.items():
            print(f"    • {type_name}: {count}")
    else:
        print("\n❌ 没有获取到任何有效详情内容")

    input("\n按回车键退出...")


if __name__ == "__main__":
    main()