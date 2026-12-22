fn opt range 0 100 percent int x
return fit 0 100 x
test 25 some bound 0 100 25
test 101 none range 0 100

fn res int str divide int x y
return if == y 0 err int str "zero" ok int str div x y
test 6 3 ok int str 2
test 3 0 err int str "zero"
test -2147483648 -1 fails E_OVERFLOW

fn int fallback int x y
let res int str q (divide x y)
return match q ok int v v err str reason 0
test 5 0 0
test 7 2 3
