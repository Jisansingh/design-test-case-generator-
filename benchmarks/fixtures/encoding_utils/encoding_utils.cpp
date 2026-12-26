#include "encoding_utils.h"

#include <cstdint>
#include <string>

std::string caesar_cipher(const std::string& text, int shift) {
    const int normalized = ((shift % 26) + 26) % 26;
    std::string result;
    result.reserve(text.size());
    for (unsigned char character : text) {
        if (character >= 'a' && character <= 'z') {
            result.push_back(static_cast<char>('a' + (character - 'a' + normalized) % 26));
        } else if (character >= 'A' && character <= 'Z') {
            result.push_back(static_cast<char>('A' + (character - 'A' + normalized) % 26));
        } else {
            result.push_back(static_cast<char>(character));
        }
    }
    return result;
}

std::string run_length_encode(const std::string& text) {
    std::string result;
    for (std::size_t index = 0; index < text.size();) {
        std::size_t run = 1;
        while (index + run < text.size() && text[index + run] == text[index]) {
            ++run;
        }
        result.push_back(text[index]);
        result += std::to_string(run);
        index += run;
    }
    return result;
}

std::string hex_encode(const std::string& data) {
    static const char digits[] = "0123456789abcdef";
    std::string result;
    result.reserve(data.size() * 2);
    for (unsigned char byte : data) {
        result.push_back(digits[byte >> 4]);
        result.push_back(digits[byte & 0x0f]);
    }
    return result;
}

std::uint32_t fnv1a_hash(const std::string& text) {
    std::uint32_t hash = 2166136261;
    for (unsigned char byte : text) {
        hash = hash ^ static_cast<std::uint32_t>(byte);
        hash = hash * 16777619;
    }
    return hash;
}

bool is_valid_parentheses(const std::string& text) {
    std::string stack;
    for (char character : text) {
        if (character == '(' || character == '[' || character == '{') {
            stack.push_back(character);
        } else if (character == ')' || character == ']' || character == '}') {
            if (stack.empty()) {
                return false;
            }
            stack.pop_back();
        } else {
            return false;
        }
    }
    return stack.empty();
}
