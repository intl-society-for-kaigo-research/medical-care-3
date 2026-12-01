local counter = 0

local function debug_log(msg)
  io.stderr:write("[fill-blank] " .. tostring(msg) .. "\n")
end

debug_log("Lua filter loaded for _anaume_ format=" .. tostring(FORMAT))

-- 1. サブフォルダ対応：階層に合わせて css / js のパスを <head> に注入
function Meta(meta)
  if not quarto.doc.is_format("html") then
    return meta
  end

  local prefix = ""
  if quarto and quarto.project and quarto.project.offset and quarto.project.offset ~= "" then
    if quarto.project.offset:sub(-1) == "/" then
      prefix = quarto.project.offset
    else
      prefix = quarto.project.offset .. "/"
    end
  end

  local css_href = prefix .. "styles/fill-blank.css"
  local js_src = prefix .. "js/fill-blank.js"

  local snippet = string.format(
    '<link rel="stylesheet" href="%s">\n<script src="%s"></script>',
    css_href,
    js_src
  )

  local raw = pandoc.RawBlock("html", snippet)
  local hi = meta["header-includes"]

  if hi == nil then
    meta["header-includes"] = pandoc.List({ raw })
  elseif pandoc.utils.type(hi) == "List" then
    hi:insert(raw)
    meta["header-includes"] = hi
  else
    meta["header-includes"] = pandoc.List({ hi, raw })
  end

  return meta
end

-- 2. 穴埋め要素の生成
local function escape_js_string(s)
  s = s:gsub("\\", "\\\\")
  s = s:gsub('"', '\\"')
  s = s:gsub("\n", "\\n")
  s = s:gsub("\r", "")
  return s
end

local function make_blank_inline(inner)
  counter = counter + 1
  local id = "fb-" .. tostring(counter)

  if quarto.doc.is_format("html") then
    local parts = {}
    for part in (inner .. "|"):gmatch("(.-)|") do
      table.insert(parts, '"' .. escape_js_string(part) .. '"')
    end

    local arg_expr
    if #parts == 1 then
      arg_expr = parts[1]
    else
      arg_expr = "{ answers: [" .. table.concat(parts, ", ") .. "] }"
    end

    local html = string.format(
      '<span id="%s"></span><script>document.addEventListener("DOMContentLoaded", function() { if (window.createFillBlank) window.createFillBlank("%s", %s); });</script>',
      id, id, arg_expr
    )
    return pandoc.RawInline("html", html)

  elseif quarto.doc.is_format("pdf") then
    return pandoc.RawInline("latex", "\\underline{\\hspace{3cm}}")
  end

  return nil
end

-- 3. インライン列から [[...]] を抽出して置換
local function process_inlines(inlines)
  local out = {}
  local i = 1
  local n = #inlines

  while i <= n do
    local el = inlines[i]

    if el.t == "Str" and el.text:find("%[%[.-%]%]") then
      local last_pos = 1
      local len = #el.text
      local matched_any = false

      for s, inner, e in el.text:gmatch("()%[%[(.-)%]%]()" ) do
        matched_any = true
        if s > last_pos then
          table.insert(out, pandoc.Str(el.text:sub(last_pos, s - 1)))
        end
        local repl = make_blank_inline(inner)
        if repl then
          table.insert(out, repl)
        else
          table.insert(out, pandoc.Str(el.text:sub(s, e - 1)))
        end
        last_pos = e
      end

      if matched_any then
        if last_pos <= len then
          table.insert(out, pandoc.Str(el.text:sub(last_pos)))
        end
        i = i + 1
      else
        table.insert(out, el)
        i = i + 1
      end

    elseif el.t == "Str" and el.text:find("%[%[") then
      local start_open_pos = el.text:find("%[%[")
      local buf = { el.text:sub(start_open_pos + 2) }
      local j = i + 1
      local found_end = false
      local end_close_pos = nil

      while j <= n do
        local nxt = inlines[j]
        if nxt.t == "Str" then
          local close_pos = nxt.text:find("%]%]")
          if close_pos then
            table.insert(buf, nxt.text:sub(1, close_pos - 1))
            end_close_pos = close_pos + 2
            found_end = true
            break
          else
            table.insert(buf, nxt.text)
          end
        elseif nxt.t == "Space" then
          table.insert(buf, " ")
        elseif nxt.t == "SoftBreak" or nxt.t == "LineBreak" then
          table.insert(buf, " ")
        elseif nxt.t == "Code" then
          table.insert(buf, nxt.text)
        end
        j = j + 1
      end

      if found_end then
        if start_open_pos > 1 then
          table.insert(out, pandoc.Str(el.text:sub(1, start_open_pos - 1)))
        end
        local inner = table.concat(buf)
        local repl = make_blank_inline(inner)
        if repl then
          table.insert(out, repl)
        end
        local tail_str = inlines[j].text:sub(end_close_pos)
        if tail_str ~= "" then
          table.insert(out, pandoc.Str(tail_str))
        end
        i = j + 1
      else
        table.insert(out, el)
        i = i + 1
      end

    else
      table.insert(out, el)
      i = i + 1
    end
  end

  return out
end

function Pandoc(doc)
  local walk_filter = {
    Inlines = function(inlines)
      return process_inlines(inlines)
    end
  }
  return doc:walk(walk_filter)
end