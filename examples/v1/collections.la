fn bool positive int x
return > x 0

fn int add int acc x
return + acc x

fn int positives vec int xs
return fold add 0 filter positive xs
test [vec int -4 1 3 0] 4
test [vec int] 0

fn int pick vec int xs int i fallback
return match at xs i some int x x none fallback
test [vec int 7 8] 1 -1 8
test [vec int] 0 -1 -1

fn int increment int x
return + x 1

fn int advance int x n
return repeat increment n x
test 4 3 7
test 4 0 4
test 4 -1 fails E_COUNT

fn array 2 int shift array 2 int xs
return map increment xs
test [array 2 int -1 3] [array 2 int 0 4]

fn int size str text
return len text
test "я🙂" 2
test "é" 2
