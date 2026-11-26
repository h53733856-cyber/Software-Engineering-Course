"""Zero-dependency Chinese Web GUI for the Campus Second-Hand Trading System."""

from decimal import Decimal, InvalidOperation
import html
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse
import uuid
from campus_trade.bootstrap import AppContainer
from campus_trade.models import ProductStatus, ReservationStatus, User, UserRole
from campus_trade.services import BusinessRuleError

STATUS_CN: dict[str, str] = {
    "DRAFT": "草稿 (DRAFT)",
    "PENDING_REVIEW": "待管理员审核 (PENDING_REVIEW)",
    "ON_SHELF": "已上架 (ON_SHELF)",
    "RESERVED": "已被预约 (RESERVED)",
    "SOLD": "已售出 (SOLD)",
    "OFF_SHELF": "已下架 (OFF_SHELF)",
    "VIOLATION_REMOVED": "违规下架 (VIOLATION_REMOVED)",
    "WAITING_SELLER": "待卖家确认 (WAITING_SELLER)",
    "CONFIRMED": "卖家已确认 (CONFIRMED)",
    "CANCELLED": "已取消 (CANCELLED)",
    "PENDING_ADMIN": "争议待裁决 (PENDING_ADMIN)",
    "COMPLETED": "交易已完成 (COMPLETED)",
    "CAMPUS_USER": "校园普通用户",
    "ADMINISTRATOR": "平台管理员",
}


class WebAppState(AppContainer):
    """Holds shared backend services and active browser session user."""

    def __init__(self, db_path: str = "campus_trade.db") -> None:
        super().__init__(db_path)
        self.current_user: User | None = None
        self.flash_message: str = ""


STATE = WebAppState()


def _esc(val: object) -> str:
    """Safely escapes values for HTML rendering."""
    return html.escape(str(val))


def _label(enum_val: str) -> str:
    """Translates enum status code into bilingual Chinese display label."""
    return STATUS_CN.get(enum_val, enum_val)


def _render_layout(body_html: str) -> bytes:
    """Wraps page content in a clean card-based Chinese CSS layout."""
    user = STATE.current_user
    nav = (
        f"<span>当前登录：<b>{_esc(user.display_name)}</b>（{_esc(_label(user.role.value))}）</span> "
        "<form method='post' action='/logout' style='display:inline'>"
        "<button class='btn-sec' type='submit'>退出登录</button></form>"
        if user
        else "<span>未登录（请在下方选择演示账号登录）</span>"
    )
    banner = (
        f"<div class='banner'>{_esc(STATE.flash_message)}</div>"
        if STATE.flash_message
        else ""
    )
    STATE.flash_message = ""
    page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <title>校园二手交易系统 - UML 驱动实现</title>
  <style>
    body {{ font-family: "Microsoft YaHei", "PingFang SC", -apple-system, sans-serif;
           background: #f1f5f9; color: #1e293b; margin: 0; padding: 0; }}
    header {{ background: #1e3a8a; color: #fff; padding: 16px 32px;
              display: flex; justify-content: space-between; align-items: center; }}
    main {{ max-width: 1080px; margin: 24px auto; padding: 0 16px; }}
    .card {{ background: #fff; border-radius: 10px; padding: 20px; margin-bottom: 20px;
             box-shadow: 0 1px 4px rgba(0,0,0,0.08); }}
    .banner {{ background: #dbeafe; border-left: 4px solid #2563eb; padding: 12px 16px;
               border-radius: 6px; margin-bottom: 18px; font-weight: 500; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 10px; }}
    th, td {{ text-align: left; padding: 10px; border-bottom: 1px solid #e2e8f0; }}
    th {{ background: #f8fafc; color: #475569; font-size: 13px; }}
    button {{ background: #2563eb; color: #fff; border: none; padding: 7px 14px;
              border-radius: 6px; cursor: pointer; font-size: 13px; }}
    button:hover {{ background: #1d4ed8; }}
    .btn-sec {{ background: #475569; }}
    .btn-danger {{ background: #dc2626; }}
    .btn-ok {{ background: #16a34a; }}
    input {{ padding: 7px 10px; border: 1px solid #cbd5e1; border-radius: 6px;
             margin-right: 8px; }}
    .badge {{ background: #e0e7ff; color: #1e40af; padding: 3px 8px; border-radius: 12px;
              font-size: 12px; font-weight: 600; }}
  </style>
</head>
<body>
  <header>
    <div><strong>校园二手交易系统（Campus Second-Hand Trading System）</strong></div>
    <div>{nav}</div>
  </header>
  <main>
    {banner}
    {body_html}
  </main>
</body>
</html>"""
    return page.encode("utf-8")


def _render_catalog_section(user: User | None, keyword: str) -> str:
    items = STATE.product_service.browse_on_shelf(keyword=keyword or None)
    rows: list[str] = []
    for prod in items:
        action_btn = ""
        if user and user.role == UserRole.CAMPUS_USER and user.user_id != prod.seller_id:
            action_btn = (
                "<form method='post' action='/reserve' style='display:inline'>"
                f"<input type='hidden' name='product_id' value='{_esc(prod.product_id)}' />"
                "<button class='btn-ok' type='submit'>立即预约</button></form>"
            )
        rows.append(
            f"<tr><td><code>{_esc(prod.product_id)}</code></td><td><b>{_esc(prod.title)}</b><br/>"
            f"<small>{_esc(prod.description)}</small></td><td>{_esc(prod.category)}</td>"
            f"<td>¥{_esc(prod.price)}</td>"
            f"<td><span class='badge'>{_esc(_label(prod.status.value))}</span></td>"
            f"<td>{action_btn}</td></tr>"
        )
    table_body = "".join(rows) or '<tr><td colspan="6">暂无符合条件的在售商品。</td></tr>'
    return f"""
    <div class="card">
      <h2>在售校园二手商品广场（用例 U2：浏览与检索商品）</h2>
      <form method="get" action="/">
        <input name="q" placeholder="输入商品标题或描述关键词..." value="{_esc(keyword)}" />
        <button type="submit">搜索商品</button>
      </form>
      <table>
        <thead><tr><th>商品编号</th><th>商品名称与描述</th><th>分类</th><th>价格</th>
        <th>当前状态</th><th>操作</th></tr></thead>
        <tbody>{table_body}</tbody>
      </table>
    </div>"""


def _render_campus_user_sections(user: User) -> str:
    my_res = STATE.db.list_reservations_for_user(user.user_id)
    res_rows: list[str] = []
    for res in my_res:
        btns = ""
        if res.status == ReservationStatus.WAITING_SELLER and res.seller_id == user.user_id:
            btns = (
                "<form method='post' action='/res_action' style='display:inline'>"
                f"<input type='hidden' name='rid' value='{_esc(res.reservation_id)}' />"
                "<button name='act' value='accept' class='btn-ok'>卖家确认预约</button> "
                "<button name='act' value='reject' class='btn-danger'>拒绝预约</button></form>"
            )
        elif res.status == ReservationStatus.CONFIRMED and res.buyer_id == user.user_id:
            btns = (
                "<form method='post' action='/res_action' style='display:inline'>"
                f"<input type='hidden' name='rid' value='{_esc(res.reservation_id)}' />"
                "<button name='act' value='complete' class='btn-ok'>买家确认成交</button>"
                "</form>"
            )
        res_rows.append(
            f"<tr><td><code>{_esc(res.reservation_id)}</code></td><td>{_esc(res.product_id)}</td>"
            f"<td>{_esc(res.buyer_id)}</td><td>{_esc(res.seller_id)}</td>"
            f"<td><span class='badge'>{_esc(_label(res.status.value))}</span></td>"
            f"<td>{btns}</td></tr>"
        )
    res_body = "".join(res_rows) or '<tr><td colspan="6">暂无预约或交易记录。</td></tr>'
    return f"""
    <div class="card">
      <h2>发布新二手商品并提交审核（用例 U3 / 活动图流程）</h2>
      <form method="post" action="/publish">
        <input name="title" placeholder="商品标题（如：高等数学教材）" required />
        <input name="category" placeholder="分类（如：Books / Electronics）" required />
        <input name="price" placeholder="价格（如：35.00）" required />
        <input name="description" placeholder="成色与交易地点说明" required />
        <button type="submit">创建草稿并提交审核</button>
      </form>
    </div>
    <div class="card">
      <h2>我的预约与线下交易闭环（用例 U5 / U6）</h2>
      <table>
        <thead><tr><th>预约单号</th><th>商品编号</th><th>买家编号</th>
        <th>卖家编号</th><th>预约状态</th><th>操作</th></tr></thead>
        <tbody>{res_body}</tbody>
      </table>
    </div>"""


def _render_admin_sections(user: User) -> str:
    pending = STATE.db.list_products(status=ProductStatus.PENDING_REVIEW)
    p_rows = [
        f"<tr><td><code>{_esc(prod.product_id)}</code></td><td>{_esc(prod.title)}</td>"
        f"<td>¥{_esc(prod.price)}</td><td>{_esc(prod.seller_id)}</td><td>"
        "<form method='post' action='/admin_review' style='display:inline'>"
        f"<input type='hidden' name='pid' value='{_esc(prod.product_id)}' />"
        "<button name='decision' value='approve' class='btn-ok'>审核通过上架</button> "
        "<button name='decision' value='reject' class='btn-danger'>驳回至草稿</button></form></td></tr>"
        for prod in pending
    ]
    pending_body = "".join(p_rows) or '<tr><td colspan="5">当前没有待审核的商品。</td></tr>'
    stats = STATE.admin_service.get_platform_statistics(user.user_id)
    return f"""
    <div class="card">
      <h2>待审核商品列表（用例 A1 / 活动图管理员泳道）</h2>
      <table>
        <thead><tr><th>商品编号</th><th>商品标题</th><th>价格</th><th>卖家编号</th><th>审核操作</th></tr></thead>
        <tbody>{pending_body}</tbody>
      </table>
    </div>
    <div class="card">
      <h2>平台运行统计概览（组件 M8 / 用例 A5）</h2>
      <p>注册用户总数：<b>{_esc(stats['total_users'])}</b> |
         商品总数：<b>{_esc(stats['total_products'])}</b> |
         已完成交易笔数：<b>{_esc(stats['completed_trades'])}</b> |
         累计成交总额：<b>¥{_esc(stats['total_trade_volume'])}</b></p>
    </div>"""


def _render_home(keyword: str = "") -> bytes:
    """Renders main dashboard adapted to Guest, Campus User, or Administrator."""
    user = STATE.current_user
    sections: list[str] = []

    if user is None:
        sections.append("""
        <div class="card">
          <h2>账号登录（用例 U1：校园邮箱身份认证）</h2>
          <form method="post" action="/login">
            <input name="email" placeholder="校园邮箱" value="bob@campus.edu.cn" required />
            <input name="password" type="password" placeholder="登录密码" value="bob123" required />
            <button type="submit">立即登录</button>
          </form>
          <p style="font-size:13px;color:#64748b;margin-top:10px;">
            内置演示账号：卖家 <code>alice@campus.edu.cn / alice123</code> |
            买家 <code>bob@campus.edu.cn / bob123</code> |
            管理员 <code>admin@campus.edu.cn / admin123</code>
          </p>
        </div>""")

    sections.append(_render_catalog_section(user, keyword))

    if user and user.role == UserRole.CAMPUS_USER:
        sections.append(_render_campus_user_sections(user))
    elif user and user.role == UserRole.ADMINISTRATOR:
        sections.append(_render_admin_sections(user))

    return _render_layout("\n".join(sections))


class CampusTradeHTTPHandler(BaseHTTPRequestHandler):
    """HTTP request handler routing browser actions to domain services."""

    def do_GET(self) -> None:  # pylint: disable=invalid-name
        """Serves the main web dashboard."""
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query).get("q", [""])[0]
        self._send_html(_render_home(keyword=query))

    def do_POST(self) -> None:  # pylint: disable=invalid-name
        """Processes login, listing publish, review, reservation, and trade completion."""
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8")
        form = {k: v[0] for k, v in parse_qs(raw).items()}
        try:
            self._dispatch_post(self.path, form)
        except (BusinessRuleError, InvalidOperation, ValueError) as exc:
            STATE.flash_message = f"操作失败：{exc}"
        self.send_response(303)
        self.send_header("Location", "/")
        self.end_headers()

    def _dispatch_post(self, path: str, form: dict[str, str]) -> None:
        if path == "/login":
            STATE.current_user = STATE.user_service.authenticate(
                form.get("email", ""), form.get("password", "")
            )
            STATE.flash_message = f"登录成功，欢迎回来：{STATE.current_user.display_name}！"
        elif path == "/logout":
            STATE.current_user = None
            STATE.flash_message = "已安全退出登录。"
        elif path == "/publish" and STATE.current_user:
            prod = STATE.product_service.create_draft(
                STATE.current_user.user_id,
                form.get("title", ""),
                form.get("description", ""),
                form.get("category", ""),
                Decimal(form.get("price", "0")),
            )
            STATE.product_service.submit_for_review(STATE.current_user.user_id, prod.product_id)
            STATE.flash_message = f"商品 {prod.product_id} 已创建并锁定提交，等待管理员审核。"
        elif path == "/admin_review" and STATE.current_user:
            approved = form.get("decision") == "approve"
            reason = "" if approved else "商品描述信息不完整，请补充后重新提交"
            STATE.product_service.review_product(
                STATE.current_user.user_id, form.get("pid", ""), approved, reason
            )
            STATE.flash_message = "审核结果已记录并更新商品状态。"
        elif path == "/reserve" and STATE.current_user:
            res = STATE.trade_service.reserve_product(
                form.get("product_id", ""),
                STATE.current_user.user_id,
                f"web_{uuid.uuid4().hex[:8]}",
            )
            STATE.flash_message = f"预约结果：{res.message}"
        elif path == "/res_action" and STATE.current_user:
            self._handle_reservation_action(form)

    def _handle_reservation_action(self, form: dict[str, str]) -> None:
        assert STATE.current_user is not None
        rid = form.get("rid", "")
        act = form.get("act", "")
        uid = STATE.current_user.user_id
        if act == "accept":
            STATE.trade_service.seller_respond_reservation(uid, rid, True)
            STATE.flash_message = "卖家已确认预约，请双方按约定进行线下交易。"
        elif act == "reject":
            STATE.trade_service.seller_respond_reservation(uid, rid, False)
            STATE.flash_message = "卖家已拒绝预约，商品已重新恢复上架状态。"
        elif act == "complete":
            tx = STATE.trade_service.confirm_trade_completed(uid, rid)
            STATE.flash_message = f"交易已完成！系统已生成不可篡改交易记录：{tx.transaction_id}"

    def _send_html(self, payload: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:  # pylint: disable=redefined-builtin
        """Suppresses noisy default stderr access logs."""


def main() -> None:
    """Starts local HTTP server on port 8000."""
    server = HTTPServer(("127.0.0.1", 8000), CampusTradeHTTPHandler)
    print("中文 Web GUI 已启动：请在浏览器打开 http://127.0.0.1:8000 （按 Ctrl+C 停止）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭 Web GUI 服务...")
    finally:
        server.server_close()
        STATE.db.close()


if __name__ == "__main__":
    main()
