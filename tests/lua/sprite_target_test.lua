local here = debug.getinfo(1, "S").source:match("@(.*[/\\])") or "./"
local h = dofile(here .. "harness.lua")

-- Setting app.sprite behaves like UIContext::onSetActiveDocument: it
-- selects the first view, even if a different view of that sprite had focus.
local function check_views(separate_panel, handler_fails)
  local p = h.plugin()
  local a, b = {id=1}, {id=2}
  local first = {sprite=a, frame=1, layer="ink"}
  local duplicate = {sprite=a, frame=3, layer="color"}
  local target_view = {sprite=b, frame=2, layer="sketch"}
  local active = duplicate
  local command = {}
  function command.GotoNextTab()
    if active == first then active = target_view
    elseif active == target_view and not separate_panel then active = duplicate
    else active = first end
  end

  local old_app, old_uuid = app, Uuid
  Uuid = function() return "test-editor" end
  app = setmetatable({sprites={a, b}, command=command}, {
    __index = function(_, key)
      if key == "activeSprite" then return active.sprite end
      if key == "editor" then return active end
      return active[key]
    end,
    __newindex = function(_, key, value)
      if key == "sprite" then active = value == a and first or target_view
      else active[key] = value end
    end,
  })
  local ok, err = pcall(function()
    local handle = p.handlers.list_sprites({})[2].spriteId
    p.handlers.undo = function()
      h.eq(active, target_view, "handler uses target view")
      if handler_fails then error("handler failed", 0) end
      return "undone"
    end
    local success, result = pcall(p.run_command, "undo", {spriteId=handle})
    h.eq(success, not handler_fails, "preserve handler outcome")
    h.eq(result, handler_fails and "handler failed" or "undone", "handler result")
    h.eq(active, separate_panel and first or duplicate, "restored view")
    h.eq(active.frame, 3, "restored frame")
    h.eq(active.layer, "color", "restored layer")
    if not separate_panel then
      h.eq(first.frame, 1, "other view keeps its frame")
      h.eq(first.layer, "ink", "other view keeps its layer")
    end
  end)
  app, Uuid = old_app, old_uuid
  if not ok then error(err, 0) end
end

return {
  ["restore the original duplicate tab after a targeted edit"] = function()
    check_views(false, false)
  end,
  ["restore the original duplicate tab after a handler error"] = function()
    check_views(false, true)
  end,
  ["preserve the editing context when the original panel is unreachable"] = function()
    check_views(true, false)
    check_views(true, true)
  end,
  ["target follows the open document and restores focus on success and error"] = function()
    local p = h.plugin()
    local first, second = {id = 7}, {id = 9}
    local active = second
    local old_app, old_uuid = app, Uuid
    Uuid = function() return "test-editor" end
    app = setmetatable({sprites = {second, first}}, {
      __index = function(_, key) if key == "activeSprite" then return active end end,
      __newindex = function(_, key, value) assert(key == "sprite"); active = value end,
    })
    local ok, err = pcall(function()
      local handle = p.handlers.list_sprites({})[2].spriteId
      app.sprites = {first, second}
      local writes = 0
      p.handlers.draw_pixel = function(params)
        h.eq(active, first, "targeted sprite")
        if params.invalid then error("invalid pixel", 0) end
        writes = writes + 1
        return "drawn"
      end
      h.eq(p.run_command("draw_pixel", {spriteId=handle}), "drawn", "result")
      h.eq(active, second, "restore original sprite")
      h.throws(function() p.run_command("draw_pixel", {spriteId=handle, invalid=true}) end,
               "invalid pixel", "propagate handler error")
      h.eq(active, second, "restore original sprite after error")
      app.sprites = {second}
      h.throws(function() p.run_command("draw_pixel", {spriteId=handle}) end,
               "unknown or closed spriteId", "reject closed handle")
      h.eq(writes, 1, "no fallback write")
    end)
    app, Uuid = old_app, old_uuid
    if not ok then error(err, 0) end
  end,
}
