mod cleanup

pub fn main() -> i64 uses [FS.Read, IO] {
    let names = fs_list_dir("bin").unwrap_or("")
    if str_eq(names, "") { print("Cannot read bin/") return 1 }
    for name in str_split(names, "\n") {
        if str_starts_with(name, "run-") {
            print(str_concat("Leftover demo directory: ", name))
            return 1
        }
    }
    return 0
}
