from __future__ import annotations

from pathlib import Path
from typing import Any

from playwright.async_api import Browser, BrowserContext, Page, async_playwright

from .config import AgentConfig


class BrowserRuntime:
    def __init__(self, config: AgentConfig):
        self.config = config
        self.playwright = None
        self.browser: Browser | None = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None

    async def start(self) -> None:
        self.playwright = await async_playwright().start()

        args = [
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-infobars",
            f"--window-size={self.config.viewport_width},{self.config.viewport_height}",
        ]

        self.browser = await self.playwright.chromium.launch(
            headless=self.config.headless,
            args=args,
        )

        self.context = await self.browser.new_context(
            viewport={"width": self.config.viewport_width, "height": self.config.viewport_height},
            user_agent=self.config.user_agent,
            java_script_enabled=True,
            ignore_https_errors=True,
        )

        await self.context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )

        hook_path = Path(__file__).parent / "instincts" / "listener_hook.js"
        if hook_path.exists():
            await self.context.add_init_script(path=hook_path)
        else:
            print(f"Warning: Listener Hook not found at {hook_path}")

        predator_path = Path(__file__).parent / "instincts" / "predator.js"
        if predator_path.exists():
            await self.context.add_init_script(path=predator_path)
            print("\U0001F996 Predator V2 injected via init_script (Time Warp Ready)")
        else:
            print(f"Warning: Predator script not found at {predator_path}")

        self.page = await self.context.new_page()

        if self.config.start_url:
            try:
                await self.page.goto(self.config.start_url, timeout=30000, wait_until="domcontentloaded")
            except Exception as exc:
                print(f"Warning: Failed to load start URL: {exc}")

    async def stop(self) -> None:
        if self.context:
            await self.context.close()
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()

    async def run_js(self, script: str) -> Any:
        if not self.page:
            raise RuntimeError("Page not initialized")
        return await self.page.evaluate(script)

    async def ensure_page(self) -> Page:
        if not self.page:
            raise RuntimeError("Page not initialized")
        return self.page
