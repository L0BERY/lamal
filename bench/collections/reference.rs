// Inputs are the benchmark's compact JSON arrays of signed 32-bit integers.
use std::hint::black_box;
use std::io::{self, Read};
use std::time::Instant;

#[cfg(map_filter)]
fn compute(xs: &[i32]) -> i32 {
    xs.iter().map(|x| x * 3 + 1).filter(|x| *x > 0).sum()
}

#[cfg(filter_fold)]
fn compute(xs: &[i32]) -> i32 {
    xs.iter().copied().filter(|x| *x > 0).fold(0, |a, b| a + b)
}

#[cfg(sort)]
fn compute(xs: &[i32]) -> i32 {
    let mut sorted = xs.to_vec();
    sorted.sort_unstable();
    sorted.get(xs.len() / 2).copied().unwrap_or(0)
}

#[cfg(sum)]
fn compute(xs: &[i32]) -> i32 {
    xs.iter().sum()
}

fn main() {
    let mut input = String::new();
    io::stdin().read_to_string(&mut input).unwrap();
    let raw = input.trim().strip_prefix("[[").unwrap().strip_suffix("]]").unwrap();
    let xs: Vec<i32> = if raw.is_empty() { vec![] } else {
        raw.split(',').map(|x| x.parse().unwrap()).collect()
    };
    let start = Instant::now();
    let output = black_box(compute(black_box(&xs)));
    let elapsed = start.elapsed().as_nanos();
    println!("{output}");
    eprintln!("{elapsed}");
}
