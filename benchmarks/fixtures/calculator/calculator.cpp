#include "calculator.h"

#include <stdexcept>

long long add(long long left, long long right) {
    return left + right;
}

long long subtract(long long left, long long right) {
    return left - right;
}

long long multiply(long long left, long long right) {
    return left * right;
}

double divide(double numerator, double denominator) {
    if (denominator == 0.0) {
        throw std::invalid_argument("denominator must not be zero");
    }
    return numerator / denominator;
}

long long factorial(int value) {
    if (value < 0) {
        throw std::invalid_argument("factorial is undefined for negative values");
    }
    long long result = 1;
    for (int factor = 2; factor <= value; ++factor) {
        result *= factor;
    }
    return result;
}

bool is_prime(int value) {
    if (value < 2) {
        return false;
    }
    for (int divisor = 2; divisor <= value / divisor; ++divisor) {
        if (value % divisor == 0) {
            return false;
        }
    }
    return true;
}

int clamp(int value, int lower, int upper) {
    if (lower > upper) {
        throw std::invalid_argument("lower bound exceeds upper bound");
    }
    if (value < lower) {
        return lower;
    }
    if (value > upper) {
        return upper;
    }
    return value;
}
