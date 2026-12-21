type Item int price count

fn int cost Item item
in and >= field price item 0 >= field count item 0
return * field price item field count item
out >= result 0
test (Item 9 3) 27
test (Item -1 1) fails E_IN
test (Item 2147483647 2) fails E_OVERFLOW
