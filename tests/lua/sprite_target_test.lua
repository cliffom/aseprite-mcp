local here = debug.getinfo(1, "S").source:match("@(.*[/\\])") or "./"
local h = dofile(here .. "harness.lua")

return {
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
