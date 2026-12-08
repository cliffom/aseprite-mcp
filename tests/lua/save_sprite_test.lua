local here = debug.getinfo(1, "S").source:match("@(.*[/\\])") or "./"
local h = dofile(here .. "harness.lua")
local handlers = h.plugin().handlers

-- Model an existing file: its presence is identical on success and failure.
local function check_save(writable, same_path, denied, explicit_path)
  local original = "/art/original.aseprite"
  local dest = same_path and original or "/art/copy.aseprite"
  local sprite = {filename=original, isModified=true}
  local permission_checked = false
  function sprite:saveCopyAs(path)
    h.eq(path, dest, "authorize the exact destination")
    if denied then error("write access denied", 0) end
    permission_checked = true
  end
  local export_scale = 3
  local function save(args)
    h.is_true(permission_checked, "permission precedes native command")
    h.eq(args.ui, false, "noninteractive save")
    h.eq(args.filename, dest, "save destination")
    if writable then
      sprite.filename = dest
      sprite.isModified = false
    end
    return true -- command completion alone does not guarantee a write
  end
  local old_app = app
  app = {
    activeSprite = sprite,
    fs = {
      filePath = function() return "/art" end,
      fileExtension = function() return "aseprite" end,
      normalizePath = function(path) return path end,
      isFile = function(path) return path == dest end,
    },
    command = {
      SaveFile = save,
      SaveFileAs = function(args)
        export_scale = 1 -- Aseprite resets save_copy preferences even on failure.
        return save(args)
      end,
    },
  }
  local ok, err = pcall(function()
    local params = {}
    if explicit_path or not same_path then params.path = dest end
    if denied then
      h.throws(function() handlers.save_sprite(params) end, "write access denied", "denial stops save")
      h.eq(sprite.filename, original, "preserve filename on denial")
      h.is_true(sprite.isModified, "preserve edits on denial")
    elseif writable then
      h.eq(handlers.save_sprite(params), "saved to " .. dest, "report saved path")
    else
      h.throws(function() handlers.save_sprite(params) end, "could not save to " .. dest, "failed overwrite")
      h.eq(sprite.filename, original, "preserve filename")
      h.is_true(sprite.isModified, "keep unsaved edits")
      h.throws(function() handlers.close_sprite({}) end, "sprite has unsaved changes", "protect edits")
    end
    if same_path then h.eq(export_scale, 3, "preserve export scale on overwrite") end
    if not same_path and not denied then h.eq(export_scale, 1, "use Save As for a new path") end
  end)
  app = old_app
  if not ok then error(err, 0) end
end

return {
  ["save_sprite preserves export settings on successful implicit overwrite"] = function() check_save(true, true) end,
  ["save_sprite preserves export settings on successful explicit overwrite"] = function() check_save(true, true, false, true) end,
  ["save_sprite preserves export settings on failed explicit overwrite"] = function() check_save(false, true, false, true) end,
  ["save_sprite stops on denied in-place write"] = function() check_save(true, true, true) end,
  ["save_sprite stops on denied Save As"] = function() check_save(true, false, true) end,
  ["save_sprite rejects a blocked overwrite of its existing file"] = function() check_save(false, true) end,
  ["save_sprite rejects a blocked save as over another file"] = function() check_save(false, false) end,
  ["save_sprite accepts a writable existing destination"] = function() check_save(true, false) end,
}
