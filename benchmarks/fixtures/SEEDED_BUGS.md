# Seeded benchmark faults

`string_utils.cpp` deliberately contains three faults for benchmark scoring. The code itself does not mark which behavior is faulty.

1. `reverse_string`: the loop omits the original first character. Correct behavior is to return every input character exactly once in reverse order; for example, `reverse_string("code")` should return `"edoc"`, and empty/single-character strings should be unchanged.
2. `is_palindrome`: the loop boundary skips an inner mirrored pair, including all comparisons for two-character inputs. It must compare every mirrored pair; for example, `"abca"` and `"ab"` are not palindromes, while `"abba"` is.
3. `trim`: leading whitespace is removed, but trailing whitespace is retained. Correct behavior is to remove whitespace from both ends while preserving internal whitespace; for example, `trim("  hello world  ")` should return `"hello world"`.

`date_utils.cpp` deliberately contains one fault for benchmark scoring.

4. `is_leap_year`: years divisible by 100 are rejected even when divisible by 400. Correct behavior follows the Gregorian rule `year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)`; for example, `2000` is a leap year, `1900` is not, and `2024` is.

`encoding_utils.cpp` deliberately contains one fault for benchmark scoring.

5. `is_valid_parentheses`: closing brackets only check that some opening bracket is pending, not that the bracket types match. Correct behavior requires each closing bracket to match the most recent unmatched opening bracket; for example, `"([)]"` is invalid while `"({[]})"` is valid.

These expected behaviors are benchmark truth. Keep seeded faults unchanged unless the benchmark definition is intentionally revised.
