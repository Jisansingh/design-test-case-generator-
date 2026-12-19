"""Render model-generated test bodies into an isolated C++17 harness."""

import json

from app.schemas_verification import TestSuite


def render_test_main(suite: TestSuite, header_include: str) -> str:
    """Return a C++17 harness. Test code uses the five EXPECT_* macros."""
    include = json.dumps(header_include)
    cases = []
    for index, test in enumerate(suite.tests):
        cases.append(f"static void test_{index}() {{\n{test.code}\n}}")
    dispatch = ",\n".join(
        "{" + json.dumps(test.name) + f", test_{i}" + "}"
        for i, test in enumerate(suite.tests)
    )
    return f'''#include {include}
#include <iostream>
#include <string>
#include <stdexcept>
#include <cmath>

struct TestFailure : std::runtime_error {{ using std::runtime_error::runtime_error; }};
#define EXPECT_TRUE(cond) do {{ if (!(cond)) throw TestFailure(std::string(__FILE__) + ":" + std::to_string(__LINE__) + " EXPECT_TRUE(" #cond ")"); }} while (false)
#define EXPECT_FALSE(cond) do {{ if ((cond)) throw TestFailure(std::string(__FILE__) + ":" + std::to_string(__LINE__) + " EXPECT_FALSE(" #cond ")"); }} while (false)
#define EXPECT_EQ(a, b) do {{ const auto& _a = (a); const auto& _b = (b); if (!(_a == _b)) throw TestFailure(std::string(__FILE__) + ":" + std::to_string(__LINE__) + " EXPECT_EQ(" #a ", " #b ")"); }} while (false)
#define EXPECT_NEAR(a, b, eps) do {{ const double _a = (a); const double _b = (b); if (std::fabs(_a - _b) > (eps)) throw TestFailure(std::string(__FILE__) + ":" + std::to_string(__LINE__) + " EXPECT_NEAR(" #a ", " #b ", " #eps ")"); }} while (false)
#define EXPECT_THROWS(expr) do {{ bool _thrown = false; try {{ (void)(expr); }} catch (...) {{ _thrown = true; }} if (!_thrown) throw TestFailure(std::string(__FILE__) + ":" + std::to_string(__LINE__) + " EXPECT_THROWS(" #expr ")"); }} while (false)

static std::string escape_json(const std::string& value) {{
    std::string out;
    for (unsigned char c : value) {{
        switch (c) {{
        case '"': out += "\\\\\\\""; break;
        case '\\\\': out += "\\\\\\\\"; break;
        case '\\n': out += "\\\\n"; break;
        case '\\r': out += "\\\\r"; break;
        case '\\t': out += "\\\\t"; break;
        default: if (c < 0x20) out += "?"; else out += static_cast<char>(c);
        }}
    }}
    return out;
}}
{chr(10).join(cases)}
using TestFn = void (*)();
struct Case {{ const char* name; TestFn run; }};
static const Case cases[] = {{{dispatch}}};
int main() {{
    for (const auto& test : cases) {{
        const char* status = "pass";
        std::string message;
        try {{ test.run(); }}
        catch (const TestFailure& e) {{ status = "fail"; message = e.what(); }}
        catch (const std::exception& e) {{ status = "crash"; message = e.what(); }}
        catch (...) {{ status = "crash"; message = "unknown exception"; }}
        std::cout << "{{\\\"name\\\":\\\"" << escape_json(test.name)
                  << "\\\",\\\"status\\\":\\\"" << status
                  << "\\\",\\\"message\\\":\\\"" << escape_json(message)
                  << "\\\"}}" << std::endl;
    }}
    return 0;
}}
'''
