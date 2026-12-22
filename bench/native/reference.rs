// Matching checked kernels for the benchmark's valid two-integer JSON inputs.
use std::io::{self, Read};

#[cfg(loop_case)]
fn step(x: i32) -> i32 {
    if x < 1000 { x + 37 } else { x - 997 }
}

#[cfg(remainder_case)]
fn step(x: i32) -> i32 {
    (x * 17 + 23) % 65521
}

fn main() {
    let mut input = String::new();
    io::stdin().read_to_string(&mut input).unwrap();
    let mut args = input.trim().trim_start_matches('[').trim_end_matches(']').split(',');
    let n: i32 = args.next().unwrap().parse().unwrap();
    let mut x: i32 = args.next().unwrap().parse().unwrap();
    assert!(n >= 0);
    #[cfg(remainder_case)]
    assert!((0..65521).contains(&x));
    for _ in 0..n {
        x = step(x);
    }
    println!("{x}");
}
