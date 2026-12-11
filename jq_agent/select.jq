to_entries | map(select(.value as $row | all($q.where[];
    . as $f | ($f.path | split(".")) as $p |
    ($row | getpath($p[:-1])) as $parent |
    ($parent | type) == "object" and ($parent | has($p[-1])) and
    (($row | getpath($p)) as $v | if $f.op == "eq" then $v == $f.value
     elif $v == null then false elif $f.op == "ge" then $v >= $f.value else $v <= $f.value end)
))) | {total: length, page: .[$q.offset:($q.offset + $q.limit)]}
