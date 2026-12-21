fn int clamp int x lo hi
in <= lo hi
return min hi max lo x
out == result if < x lo lo if > x hi hi x
test -2 0 9 0
test 5 0 9 5
test 15 0 9 9
test 4 3 3 3
