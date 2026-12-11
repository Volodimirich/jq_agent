# jqschema structure discovery (github/gh-aw, .github/skills/jqschema):
# scalar values become types, arrays use one representative item.
def jqschema:
  if type == "object" then map_values(jqschema)
  elif type == "array" then .[:1] | map(jqschema)
  else type end;

# Each input is a validated row. Merge the distinct row shapes so that
# optional keys, nulls and keys appearing in later rows remain discoverable.
def row_paths:
  map(jqschema) | unique
  | [ .[] | paths(type == "string" or type == "array") as $p
      | select(all($p[]; type == "string"))
      | getpath($p) as $t
      | {key: ($p | join(".")),
         type: (if ($t | type) == "array" then
                  if ($t | length) == 0 then "array" else "array<" + $t[0] + ">" end
                else $t end)} ]
  | group_by(.key)
  | map({key: .[0].key, value: (map(.type) | unique
         | if any(.[]; startswith("array<")) then . - ["array"] else . end | join("|"))})
  | from_entries;

del(.D9) as $observations
| {observation_paths: ([$observations[][]] | row_paths),
   datasets: ($observations | with_entries(.value |= {
     fields: (map(.field) | unique), scopes: (map(.entity.scope) | unique)
   })),
   D9: {instrument_paths: (.D9.instruments | row_paths),
        source_paths: ([.D9 | del(.instruments)] | row_paths)}}
