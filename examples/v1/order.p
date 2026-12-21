use prices

fn int total vec prices.Item items
let vec int costs map prices.cost items
assert == len items len costs
return sum costs
out >= result 0
test [vec prices.Item] 0
test [vec prices.Item (prices.Item 9 3) (prices.Item 5 1)] 32
test [vec prices.Item (prices.Item 4 -1)] fails E_IN

fn int main vec prices.Item items int budget
in >= budget 0
let int amount (total items)
return max 0 - budget amount
out and >= result 0 <= result budget
test [vec prices.Item (prices.Item 9 3) (prices.Item 5 1)] 50 18
test [vec prices.Item (prices.Item 7 3)] 10 0
