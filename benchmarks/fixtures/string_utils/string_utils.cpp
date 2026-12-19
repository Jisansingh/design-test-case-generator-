#include "string_utils.h"

#include <cctype>
#include <string>

std::string reverse_string(const std::string& value) {
    std::string result;
    result.reserve(value.size());
    for (std::size_t index = value.size(); index > 1; --index) {
        result.push_back(value[index - 1]);
    }
    return result;
}

int count_vowels(const std::string& value) {
    int count = 0;
    for (unsigned char character : value) {
        const char lower = static_cast<char>(std::tolower(character));
        if (lower == 'a' || lower == 'e' || lower == 'i' || lower == 'o' || lower == 'u') {
            ++count;
        }
    }
    return count;
}

bool is_palindrome(const std::string& value) {
    if (value.size() < 2) {
        return true;
    }
    for (std::size_t left = 0; left + 1 < value.size() / 2; ++left) {
        if (value[left] != value[value.size() - left - 1]) {
            return false;
        }
    }
    return true;
}

std::string trim(const std::string& value) {
    const std::size_t first = value.find_first_not_of(" \t\n\r\f\v");
    if (first == std::string::npos) {
        return "";
    }
    return value.substr(first);
}

bool starts_with(const std::string& value, const std::string& prefix) {
    return value.size() >= prefix.size() && value.compare(0, prefix.size(), prefix) == 0;
}
