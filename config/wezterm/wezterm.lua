local wezterm = require("wezterm")

local config = wezterm.config_builder()

local is_windows = wezterm.target_triple:find("windows") ~= nil
local is_macos = wezterm.target_triple:find("darwin") ~= nil

config.color_scheme = "rose-pine-moon"
config.font = wezterm.font_with_fallback({
  "Hack Nerd Font",
  "HackNerdFont-Regular",
  "Cascadia Mono",
  "Consolas",
  "Menlo",
  "Monaco",
  "Courier New",
})
config.font_size = 15.0
config.window_background_opacity = 0.8
config.hide_tab_bar_if_only_one_tab = true

if is_macos then
  config.macos_window_background_blur = 50
  config.window_decorations = "RESIZE"
elseif is_windows then
  config.win32_system_backdrop = "Acrylic"
  config.window_decorations = "INTEGRATED_BUTTONS|RESIZE"
else
  config.window_decorations = "RESIZE"
end

-- Dim unfocused windows so the focused one is obvious at a glance.
local UNFOCUSED_FOREGROUND_TEXT_HSB = { hue = 1.0, saturation = 0.25, brightness = 0.45 }
local UNFOCUSED_WINDOW_BACKGROUND_OPACITY = 0.62

-- get_config_overrides() hands back a copy, so the current value is never the
-- same table we last stored; compare the fields instead of the identity.
local function same_text_hsb(actual, expected)
  if actual == expected then
    return true
  end

  if type(actual) ~= "table" or type(expected) ~= "table" then
    return false
  end

  return actual.hue == expected.hue
    and actual.saturation == expected.saturation
    and actual.brightness == expected.brightness
end

wezterm.on("window-focus-changed", function(window, _pane)
  local overrides = window:get_config_overrides() or {}
  local is_focused = window:is_focused()

  local text_hsb = is_focused and nil or UNFOCUSED_FOREGROUND_TEXT_HSB
  local opacity = is_focused and nil or UNFOCUSED_WINDOW_BACKGROUND_OPACITY

  if same_text_hsb(overrides.foreground_text_hsb, text_hsb)
    and overrides.window_background_opacity == opacity then
    return
  end

  overrides.foreground_text_hsb = text_hsb
  overrides.window_background_opacity = opacity
  window:set_config_overrides(overrides)
end)

return config
