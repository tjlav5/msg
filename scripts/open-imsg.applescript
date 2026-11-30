-- Opens or focuses imsg-tui in macOS Terminal.app.
-- Paste this into an Apple Shortcuts "Run AppleScript" action,
-- then choose File -> Add to Dock for a native macOS Dock icon.

tell application "Terminal"
	activate
	-- If an imsg window is already open, focus it instead of opening a duplicate
	repeat with w in windows
		if name of w contains "imsg" then
			set index of w to 1
			return
		end if
	end repeat

	-- Launch cleanly; `exec` lets Terminal close the window automatically on Ctrl+Q
	do script "export PATH=\"$HOME/.local/bin:/opt/homebrew/bin:$PATH\" && exec msg"
	set custom title of front window to "imsg"
end tell
