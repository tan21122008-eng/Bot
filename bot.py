
import os
import sys
import math
import difflib
import asyncio
import logging
import threading

import aiohttp
import discord

from flask import Flask
from discord.ext import commands, tasks


# =========================================================
# 1. CẤU HÌNH LOG
# =========================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

log = logging.getLogger("AOTR-Bot")


# =========================================================
# 2. FLASK WEB SERVER - DÀNH CHO RENDER
# =========================================================

app = Flask(__name__)

PORT = int(os.environ.get("PORT", 10000))


@app.route("/")
def home():
    return "AOTR Value Bot đang hoạt động! ✅", 200


@app.route("/health")
def health():
    return {
        "status": "online",
        "bot": "AOTR Value Bot"
    }, 200


def run_web():
    log.info("🌐 Đang khởi động Flask...")
    app.run(
        host="0.0.0.0",
        port=PORT,
        debug=False,
        use_reloader=False
    )


flask_thread = threading.Thread(
    target=run_web,
    daemon=True
)
flask_thread.start()


# =========================================================
# 3. CẤU HÌNH BOT
# =========================================================

DISCORD_TOKEN = os.environ.get("DISCORD_BOT_TOKEN")

SUPABASE_URL = os.environ.get(
    "SUPABASE_URL",
    "https://kcxzghpcfobpnlvlvtib.supabase.co"
).rstrip("/")

SUPABASE_KEY = os.environ.get("SUPABASE_KEY")

SITE_BASE = "https://www.aotrvalue.com"

VIZ_TO_SCROLLS = 300

CACHE_REFRESH_MINUTES = 30

PAGE_SIZE = 20


if not DISCORD_TOKEN:
    log.critical("❌ Thiếu DISCORD_BOT_TOKEN!")
    sys.exit(1)

if not SUPABASE_KEY:
    log.critical("❌ Thiếu SUPABASE_KEY!")
    sys.exit(1)


# =========================================================
# 4. KHỞI TẠO DISCORD
# =========================================================

intents = discord.Intents.default()
intents.message_content = True

bot = commands.Bot(
    command_prefix="!",
    intents=intents,
    help_command=None
)

item_cache = []

cache_loaded = False


# =========================================================
# 5. LẤY DỮ LIỆU TỪ SUPABASE
# =========================================================

async def fetch_all_items() -> list[dict]:

    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
    }

    all_items = []

    page_size = 1000
    offset = 0

    timeout = aiohttp.ClientTimeout(total=30)

    async with aiohttp.ClientSession(
        timeout=timeout
    ) as session:

        while True:

            url = (
                f"{SUPABASE_URL}/rest/v1/items"
                f"?select=id,name,value,demand,rate_of_change,prestige,status,"
                f"obtained_from,gem_tax,gold_tax,category,rarity,emoji"
                f"&order=value.desc"
                f"&limit={page_size}&offset={offset}"
            )

            async with session.get(
                url,
                headers=headers
            ) as response:

                if response.status != 200:
                    body = await response.text()

                    raise RuntimeError(
                        f"Supabase HTTP {response.status}: {body[:500]}"
                    )

                data = await response.json()

                if not isinstance(data, list):
                    raise RuntimeError(
                        "Supabase trả về dữ liệu không hợp lệ."
                    )

                if not data:
                    break

                all_items.extend(data)

                if len(data) < page_size:
                    break

                offset += page_size

    return all_items


# =========================================================
# 6. TIỆN ÍCH ĐỊNH DẠNG
# =========================================================

def safe_float(value, default=0.0):

    try:
        return float(value or 0)
    except (ValueError, TypeError):
        return default


def safe_int(value, default=0):

    try:
        return int(float(value or 0))
    except (ValueError, TypeError):
        return default


def fmt_viz(value: float) -> str:

    value = safe_float(value)

    if value >= 1_000_000_000:
        return f"{value / 1_000_000_000:.2f}B"

    if value >= 1_000_000:
        return f"{value / 1_000_000:.2f}M"

    if value >= 1_000:
        return f"{value / 1_000:.1f}K"

    return f"{value:,.2f}"


def fmt_scrolls(scrolls: float) -> str:

    scrolls = safe_float(scrolls)

    if scrolls >= 1_000_000:
        return f"{scrolls / 1_000_000:.2f}M"

    if scrolls >= 1_000:
        return f"{scrolls / 1_000:.1f}K"

    return f"{int(scrolls):,}"


def demand_bar(demand) -> str:

    d = max(0, min(10, safe_int(demand)))

    return "█" * d + "░" * (10 - d) + f"  {d}/10"


def get_thumbnail(item: dict):

    emoji = str(item.get("emoji") or "").strip()

    if not emoji:
        return None

    if emoji.startswith("https://") or emoji.startswith("http://"):
        return emoji

    if emoji.startswith("/"):
        return f"{SITE_BASE}{emoji}"

    return None


def get_item_name(item: dict) -> str:

    return str(item.get("name") or "").strip()


def normalize(text: str) -> str:

    return str(text).lower().strip()


# =========================================================
# 7. TÌM KIẾM VẬT PHẨM
# =========================================================

def find_item(query: str):

    q = normalize(query)

    if not q:
        return None

    # Tìm chính xác
    for item in item_cache:

        if normalize(get_item_name(item)) == q:
            return item

    # Tìm gần đúng
    names = [
        normalize(get_item_name(item))
        for item in item_cache
    ]

    matches = difflib.get_close_matches(
        q,
        names,
        n=1,
        cutoff=0.35
    )

    if matches:

        for item in item_cache:

            if normalize(get_item_name(item)) == matches[0]:
                return item

    return None


def search_items(query: str, limit: int = 20):

    q = normalize(query)

    if not q:
        return []

    # Tìm theo tên có chứa từ khóa
    exact = [
        item for item in item_cache
        if q in normalize(get_item_name(item))
    ]

    if exact:
        return exact[:limit]

    # Tìm gần đúng
    names = [
        normalize(get_item_name(item))
        for item in item_cache
    ]

    fuzzy = difflib.get_close_matches(
        q,
        names,
        n=limit,
        cutoff=0.3
    )

    return [
        item for item in item_cache
        if normalize(get_item_name(item)) in fuzzy
    ][:limit]


# =========================================================
# 8. HỆ THỐNG EMBED
# =========================================================

ROC_VI = {
    "Rising": "📈 Đang Tăng",
    "Falling": "📉 Đang Giảm",
    "Stable": "➡️ Ổn Định",
    "Overpriced": "⚠️ Quá Giá",
}

ROC_COLOR = {
    "Rising": 0x2ECC71,
    "Falling": 0xE74C3C,
    "Stable": 0xF1C40F,
    "Overpriced": 0xE67E22,
}


def build_embed(item: dict):

    viz = safe_float(item.get("value"))

    scrolls = viz * VIZ_TO_SCROLLS

    roc = item.get("rate_of_change") or "Stable"

    embed = discord.Embed(
        title=f"⚔️  {get_item_name(item)}",
        color=ROC_COLOR.get(roc, 0xC4A04A)
    )

    thumb = get_thumbnail(item)

    if thumb:
        embed.set_thumbnail(url=thumb)

    tax_label = ""

    gem_tax = safe_int(item.get("gem_tax"))
    gold_tax = safe_int(item.get("gold_tax"))

    if gem_tax:
        tax_label = f"{gem_tax:,} 💜"

    elif gold_tax:
        tax_label = f"{gold_tax:,} 🟡"

    obtained = str(
        item.get("obtained_from") or ""
    ).strip()

    category = item.get("category") or "—"

    rows = [
        ("💎 Giá Viz", f"`{fmt_viz(viz)}`"),
        ("📜 Số Scroll", f"`{fmt_scrolls(scrolls)}`"),
        ("🔥 Độ Hot", f"`{demand_bar(item.get('demand'))}`"),
        ("➡️ Xu Hướng", ROC_VI.get(roc, str(roc))),
        ("📦 Phân Loại", str(category)),
    ]

    if obtained:
        rows.append(
            ("🎁 Cách Sở Hữu", obtained)
        )

    if tax_label:
        rows.append(
            ("💸 Thuế", tax_label)
        )

    embed.description = "\n".join(
        f"**{key}** — {value}"
        for key, value in rows
    )

    embed.set_footer(
        text="AOTR Value Bot • Data from aotrvalue.com"
    )

    return embed


def build_error_embed(message: str):

    return discord.Embed(
        description=f"❌ {message}",
        color=0xE74C3C
    )


def build_warning_embed(message: str):

    return discord.Embed(
        description=message,
        color=0xF1C40F
    )


def build_info_embed(
    title: str,
    description: str = "",
    color: int = 0xC4A04A
):

    embed = discord.Embed(
        title=title,
        color=color
    )

    if description:
        embed.description = description

    return embed


# =========================================================
# 9. SỰ KIỆN BOT
# =========================================================

@bot.event
async def on_ready():

    global item_cache
    global cache_loaded

    log.info("========================================")

    log.info(
        f"✅ Bot {bot.user} đã online!"
    )

    # Chỉ tải dữ liệu lần đầu
    if not cache_loaded:

        try:

            log.info("📥 Đang tải dữ liệu Supabase...")

            updated = await fetch_all_items()

            item_cache = updated

            cache_loaded = True

            log.info(
                f"✅ Đã tải {len(item_cache)} vật phẩm!"
            )

        except Exception:

            log.exception(
                "❌ Không thể tải dữ liệu Supabase!"
            )

    await bot.change_presence(
        activity=discord.Game(
            name="!gia [vật phẩm] | !banggia"
        )
    )

    if not refresh_cache.is_running():
        refresh_cache.start()

    log.info("========================================")


# =========================================================
# 10. TỰ ĐỘNG CẬP NHẬT CACHE
# =========================================================

@tasks.loop(minutes=CACHE_REFRESH_MINUTES)
async def refresh_cache():

    global item_cache

    try:

        log.info("🔄 Đang cập nhật dữ liệu...")

        updated = await fetch_all_items()

        if updated:

            item_cache = updated

            log.info(
                f"✅ Cache cập nhật thành công: {len(item_cache)} vật phẩm."
            )

        else:

            log.warning(
                "⚠️ Không có dữ liệu mới. Giữ cache cũ."
            )

    except Exception:

        log.exception(
            "❌ Lỗi khi cập nhật cache!"
        )


@refresh_cache.before_loop
async def before_refresh_cache():

    await bot.wait_until_ready()


# =========================================================
# 11. LỆNH !GIA
# =========================================================

@bot.command(
    name="gia",
    aliases=["kiemtra", "check", "price", "value"]
)
async def check_item(ctx, *, item_name: str = None):

    if not item_name:

        await ctx.send(
            embed=build_error_embed(
                "Bạn chưa nhập tên vật phẩm!\n"
                "👉 Ví dụ: `!gia Attack Serum`"
            )
        )

        return

    if not item_cache:

        await ctx.send(
            embed=build_warning_embed(
                "⏳ Dữ liệu đang tải. Vui lòng thử lại sau."
            )
        )

        return

    item = find_item(item_name)

    if not item:

        await ctx.send(
            embed=build_error_embed(
                f"Không tìm thấy **{item_name}**.\n"
                f"💡 Dùng `!banggia` để xem bảng giá."
            )
        )

        return

    await ctx.send(
        embed=build_embed(item)
    )


# =========================================================
# 12. LỆNH !TIMKIEM
# =========================================================

@bot.command(
    name="timkiem",
    aliases=["search", "tim"]
)
async def cmd_search(ctx, *, query: str = None):

    if not query:

        await ctx.send(
            embed=build_error_embed(
                "Bạn chưa nhập từ khóa!\n"
                "👉 Ví dụ: `!timkiem Serum`"
            )
        )

        return

    if not item_cache:

        await ctx.send(
            embed=build_warning_embed(
                "⏳ Dữ liệu đang tải."
            )
        )

        return

    results = search_items(query)

    if not results:

        await ctx.send(
            embed=build_error_embed(
                f"Không tìm thấy vật phẩm khớp với **{query}**."
            )
        )

        return

    lines = []

    for i, item in enumerate(results, 1):

        viz = safe_float(item.get("value"))

        scrolls = viz * VIZ_TO_SCROLLS

        roc = item.get("rate_of_change") or ""

        icon = {
            "Rising": "📈",
            "Falling": "📉",
            "Overpriced": "⚠️"
        }.get(roc, "➡️")

        lines.append(
            f"`{i:>2}.` {icon} **{get_item_name(item)}**\n"
            f"      💎 {fmt_viz(viz)} viz"
            f"  •  📜 {fmt_scrolls(scrolls)} scroll"
        )

    embed = build_info_embed(
        title=f'🔍 Kết Quả: "{query}" ({len(results)} vật phẩm)'
    )

    embed.description = "\n".join(lines)

    await ctx.send(embed=embed)


# =========================================================
# 13. BẢNG GIÁ - PHÂN TRANG
# =========================================================

class ValuesView(discord.ui.View):

    def __init__(
        self,
        items: list,
        author_id: int,
        title: str = ""
    ):

        super().__init__(timeout=120)

        self.items = items
        self.author_id = author_id

        self.title = title or (
            f"📋 Bảng Giá AOTR ({len(items)} vật phẩm)"
        )

        self.page = 0

        self.total_pages = max(
            1,
            math.ceil(len(items) / PAGE_SIZE)
        )

        self._sync_buttons()

    def _sync_buttons(self):

        self.prev_btn.disabled = (
            self.page == 0
        )

        self.next_btn.disabled = (
            self.page >= self.total_pages - 1
        )

        self.page_label.label = (
            f"Trang {self.page + 1}/{self.total_pages}"
        )

    def make_embed(self):

        start = self.page * PAGE_SIZE

        chunk = self.items[
            start:start + PAGE_SIZE
        ]

        embed = discord.Embed(
            title=self.title,
            color=0xC4A04A
        )

        lines = []

        for i, item in enumerate(
            chunk,
            start=start + 1
        ):

            viz = safe_float(item.get("value"))

            scrolls = viz * VIZ_TO_SCROLLS

            roc = item.get("rate_of_change") or ""

            icon = {
                "Rising": "📈",
                "Falling": "📉",
                "Overpriced": "⚠️"
            }.get(roc, "➡️")

            lines.append(
                f"`{i:>3}.` {icon} **{get_item_name(item)}**\n"
                f"       💎 {fmt_viz(viz)} viz"
                f"  •  📜 {fmt_scrolls(scrolls)} scroll"
            )

        embed.description = "\n".join(lines)

        embed.set_footer(
            text=f"Trang {self.page + 1}/{self.total_pages}"
        )

        return embed

    async def interaction_check(
        self,
        interaction: discord.Interaction
    ) -> bool:

        if interaction.user.id != self.author_id:

            await interaction.response.send_message(
                "❌ Chỉ người sử dụng lệnh mới được lật trang.",
                ephemeral=True
            )

            return False

        return True

    @discord.ui.button(
        label="◀ Trước",
        style=discord.ButtonStyle.secondary
    )
    async def prev_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button
    ):

        self.page = max(0, self.page - 1)

        self._sync_buttons()

        await interaction.response.edit_message(
            embed=self.make_embed(),
            view=self
        )

    @discord.ui.button(
        label="Trang 1/1",
        style=discord.ButtonStyle.primary,
        disabled=True
    )
    async def page_label(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button
    ):

        pass

    @discord.ui.button(
        label="Tiếp ▶",
        style=discord.ButtonStyle.secondary
    )
    async def next_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button
    ):

        self.page = min(
            self.total_pages - 1,
            self.page + 1
        )

        self._sync_buttons()

        await interaction.response.edit_message(
            embed=self.make_embed(),
            view=self
        )


# =========================================================
# 14. LỆNH !BANGGIA
# =========================================================

@bot.command(
    name="banggia",
    aliases=["danhsach", "vatpham", "values", "list"]
)
async def cmd_values(ctx, *, category: str = None):

    if not item_cache:

        await ctx.send(
            embed=build_warning_embed(
                "⏳ Đang tải dữ liệu, vui lòng thử lại."
            )
        )

        return

    items = item_cache

    title = ""

    if category:

        items = [
            item for item in item_cache
            if normalize(item.get("category") or "")
            == normalize(category)
        ]

        if not items:

            await ctx.send(
                embed=build_error_embed(
                    f"Không tìm thấy phân loại **{category}**.\n"
                    "📂 Gõ `!phanloai` để xem danh sách."
                )
            )

            return

        title = (
            f"📦 {category} ({len(items)} vật phẩm)"
        )

    view = ValuesView(
        items,
        ctx.author.id,
        title=title
    )

    await ctx.send(
        embed=view.make_embed(),
        view=view
    )


# =========================================================
# 15. LỆNH !PHANLOAI
# =========================================================

@bot.command(
    name="phanloai",
    aliases=["loai", "categories", "cats"]
)
async def cmd_categories(ctx):

    if not item_cache:

        await ctx.send(
            embed=build_warning_embed(
                "⏳ Dữ liệu đang tải."
            )
        )

        return

    cats = sorted({
        str(item.get("category"))
        for item in item_cache
        if item.get("category")
    })

    embed = build_info_embed(
        title="📂 Danh Sách Phân Loại"
    )

    embed.description = "\n".join(
        f"• **{category}**"
        for category in cats
    )

    await ctx.send(embed=embed)


# =========================================================
# 16. LỆNH !TOP
# =========================================================

@bot.command(
    name="top",
    aliases=["xephang"]
)
async def cmd_top(ctx, count: int = 10):

    if not item_cache:

        await ctx.send(
            embed=build_warning_embed(
                "⏳ Dữ liệu đang tải."
            )
        )

        return

    count = min(max(count, 1), 25)

    embed = build_info_embed(
        title=f"🏆 Top {count} Vật Phẩm Giá Trị Nhất",
        color=0xFFD700
    )

    lines = []

    for i, item in enumerate(
        item_cache[:count],
        1
    ):

        viz = safe_float(item.get("value"))

        lines.append(
            f"`#{i:>2}` **{get_item_name(item)}** — "
            f"{fmt_viz(viz)} viz / "
            f"{fmt_scrolls(viz * VIZ_TO_SCROLLS)} scroll"
        )

    embed.description = "\n".join(lines)

    await ctx.send(embed=embed)


# =========================================================
# 17. LỆNH !HUONGDAN
# =========================================================

@bot.command(
    name="huongdan",
    aliases=["lenh", "trogiup", "aotr", "help"]
)
async def cmd_help(ctx):

    embed = build_info_embed(
        title="⚔️ AOTR Value Bot — Hướng Dẫn",
        description="Bot tra giá vật phẩm Attack on Titan Revolution."
    )

    embed.add_field(
        name="🔍 !gia <tên vật phẩm>",
        value=(
            "Xem giá Viz và số Scroll của vật phẩm.\n"
            "Alias: `!kiemtra` `!check` `!price` `!value`"
        ),
        inline=False
    )

    embed.add_field(
        name="🔎 !timkiem <từ khóa>",
        value=(
            "Tìm nhiều vật phẩm theo từ khóa.\n"
            "Alias: `!tim` `!search`"
        ),
        inline=False
    )

    embed.add_field(
        name="📋 !banggia [phân loại]",
        value=(
            "Duyệt bảng giá, có nút lật trang.\n"
            "Alias: `!danhsach` `!vatpham` `!values`"
        ),
        inline=False
    )

    embed.add_field(
        name="📂 !phanloai",
        value=(
            "Xem tất cả phân loại vật phẩm.\n"
            "Alias: `!loai` `!categories`"
        ),
        inline=False
    )

    embed.add_field(
        name="🏆 !top [số]",
        value=(
            "Xem top vật phẩm giá trị nhất.\n"
            "Mặc định 10, tối đa 25."
        ),
        inline=False
    )

    embed.add_field(
        name="💱 Tỷ lệ",
        value=(
            f"`1 Viz = {VIZ_TO_SCROLLS} Scrolls`\n"
            "Dữ liệu tự cập nhật mỗi 30 phút."
        ),
        inline=False
    )

    embed.set_footer(
        text="AOTR Value Bot"
    )

    await ctx.send(embed=embed)


# =========================================================
# 18. XỬ LÝ LỖI LỆNH
# =========================================================

@bot.event
async def on_command_error(ctx, error):

    if isinstance(error, commands.CommandNotFound):

        return

    if isinstance(error, commands.MissingRequiredArgument):

        await ctx.send(
            embed=build_error_embed(
                "Thiếu thông tin lệnh. Gõ `!huongdan` để xem cách sử dụng."
            )
        )

        return

    if isinstance(error, commands.BadArgument):

        await ctx.send(
            embed=build_error_embed(
                "Thông tin nhập không hợp lệ."
            )
        )

        return

    if isinstance(error, commands.CommandOnCooldown):

        await ctx.send(
            embed=build_warning_embed(
                f"⏳ Vui lòng đợi {error.retry_after:.1f} giây."
            )
        )

        return

    log.error(
        "Lỗi lệnh %s: %s",
        ctx.command,
        error,
        exc_info=(
            type(error),
            error,
            error.__traceback__
        )
    )

    try:

        await ctx.send(
            embed=build_error_embed(
                "Đã xảy ra lỗi khi thực hiện lệnh."
            )
        )

    except discord.HTTPException:

        pass


# =========================================================
# 19. KHỞI ĐỘNG BOT
# =========================================================

async def main():

    log.info("🚀 AOTR Value Bot đang khởi động...")

    try:

        await bot.start(DISCORD_TOKEN)

    finally:

        if not bot.is_closed():
            await bot.close()

        log.info("🛑 Bot đã dừng.")


if __name__ == "__main__":

    try:

        asyncio.run(main())

    except discord.LoginFailure:

        log.critical(
            "❌ Discord token không hợp lệ. Hãy kiểm tra token mới."
        )

        sys.exit(1)

    except KeyboardInterrupt:

        log.info("Bot được dừng thủ công.")

    except Exception:

        log.exception(
            "❌ Bot gặp lỗi nghiêm trọng!"
        )

        sys.exit(1)
