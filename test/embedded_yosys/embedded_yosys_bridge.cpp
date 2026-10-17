#include "../../src/embedded_yosys.h"
#include "../../include/phy_engine/phy_lab_wrapper/utility/json.hpp"

#include <chrono>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <string>
#include <tuple>
#include <unordered_map>
#include <unordered_set>

namespace
{
    using json = nlohmann::json;
    using values = std::unordered_map<int, bool>;

    std::unordered_map<std::string, std::uint64_t> evaluate(
        json const& module, std::unordered_map<std::string, std::uint64_t> const& inputs)
    {
        values nets{};
        for(auto const& item: module.at("ports").items())
        {
            if(item.value().at("direction") != "input") { continue; }
            auto const value = inputs.at(item.key());
            auto const& bits = item.value().at("bits");
            for(std::size_t bit{}; bit < bits.size(); ++bit) { nets[bits[bit].get<int>()] = ((value >> bit) & 1u) != 0; }
        }
        auto read = [&](json const& bit) -> bool
        {
            if(bit.is_string())
            {
                auto const constant = bit.get<std::string>();
                if(constant == "0") { return false; }
                if(constant == "1") { return true; }
                throw std::runtime_error("unexpected X/Z in combinational bridge test");
            }
            return nets.at(bit.get<int>());
        };
        std::unordered_set<std::string> done{};
        auto const& cells = module.at("cells");
        while(done.size() < cells.size())
        {
            bool progress{};
            for(auto const& item: cells.items())
            {
                if(done.contains(item.key())) { continue; }
                auto const type = item.value().at("type").get<std::string>();
                auto const& connections = item.value().at("connections");
                bool ready = true;
                for(auto const& port: item.value().at("port_directions").items())
                {
                    if(port.value() != "input") { continue; }
                    for(auto const& bit: connections.at(port.key()))
                    {
                        if(bit.is_number() && !nets.contains(bit.get<int>())) { ready = false; }
                    }
                }
                if(!ready) { continue; }
                auto get = [&](char const* port) { return read(connections.at(port).at(0)); };
                auto put = [&](char const* port, bool value)
                {
                    if(!connections.contains(port)) { return; } // opt_clean may remove a dead macro output.
                    auto const& bit = connections.at(port).at(0);
                    if(bit.is_number()) { nets[bit.get<int>()] = value; }
                    else if(read(bit) != value) { throw std::runtime_error("constant output disagrees with mapped function"); }
                };
                if(type == "$_NOT_") { put("Y", !get("A")); }
                else if(type == "$_BUF_") { put("Y", get("A")); }
                else if(type == "$_AND_") { put("Y", get("A") && get("B")); }
                else if(type == "$_NAND_") { put("Y", !(get("A") && get("B"))); }
                else if(type == "$_OR_") { put("Y", get("A") || get("B")); }
                else if(type == "$_NOR_") { put("Y", !(get("A") || get("B"))); }
                else if(type == "$_XOR_") { put("Y", get("A") != get("B")); }
                else if(type == "$_XNOR_") { put("Y", get("A") == get("B")); }
                else if(type == "$_ANDNOT_") { put("Y", get("A") && !get("B")); }
                else if(type == "$_ORNOT_") { put("Y", get("A") || !get("B")); }
                else if(type == "$_MUX_") { put("Y", get("S") ? get("B") : get("A")); }
                else if(type == "PE_FULL_ADDER" || type == "PE_HALF_ADDER")
                {
                    auto const sum = unsigned(get("A")) + unsigned(get("B")) + (type == "PE_FULL_ADDER" ? unsigned(get("CI")) : 0u);
                    put("Y", (sum & 1u) != 0);
                    put("CO", sum >= 2u);
                }
                else if(type == "PE_FULL_SUBTRACTOR" || type == "PE_HALF_SUBTRACTOR")
                {
                    auto const a=get("A"), b=get("B");
                    auto const bin=type=="PE_FULL_SUBTRACTOR" && get("BI");
                    put("Y", ((unsigned(a)+unsigned(b)+unsigned(bin))&1u)!=0);
                    put("BO", unsigned(!a)+unsigned(b)+unsigned(bin)>=2u);
                }
                else if(type != "$scopeinfo") { throw std::runtime_error("unsupported test evaluator cell: " + type); }
                done.insert(item.key());
                progress = true;
            }
            if(!progress) { throw std::runtime_error("mapped combinational graph did not settle"); }
        }
        std::unordered_map<std::string, std::uint64_t> outputs{};
        for(auto const& item: module.at("ports").items())
        {
            if(item.value().at("direction") != "output") { continue; }
            auto const& bits = item.value().at("bits");
            std::uint64_t value{};
            for(std::size_t bit{}; bit < bits.size(); ++bit) { value |= std::uint64_t(read(bits[bit])) << bit; }
            outputs.emplace(item.key(), value);
        }
        return outputs;
    }

    struct temporary_directory
    {
        std::filesystem::path path{};
        temporary_directory()
        {
            auto const suffix = std::chrono::steady_clock::now().time_since_epoch().count();
            path = std::filesystem::temp_directory_path() / ("pe-embedded-yosys-" + std::to_string(suffix));
            if(!std::filesystem::create_directory(path)) { throw std::runtime_error("cannot create bridge test directory"); }
        }
        ~temporary_directory()
        {
            std::error_code error{};
            std::filesystem::remove_all(path, error);
        }
    };
}

int main()
{
    temporary_directory temporary{};
    auto const include = temporary.path / "width.vh";
    auto const input = temporary.path / "source with spaces.v";
    {
        std::ofstream stream(include);
        stream << "`define WIDTH 4\n";
    }
    {
        std::ofstream stream(input);
        stream << R"(`include "width.vh"
module child(input [`WIDTH-1:0] a, output [`WIDTH-1:0] y);
  wire [`WIDTH-1:0] __pe_yosys_escaped_0;
  wire [`WIDTH-1:0] \escaped.name ;
  assign __pe_yosys_escaped_0 = a + 1'b1;
  assign \escaped.name = __pe_yosys_escaped_0 ^ a;
  assign y = \escaped.name ;
endmodule
module top(input [`WIDTH-1:0] a, output [`WIDTH-1:0] y);
  child nested(.a(a), .y(y));
endmodule
)";
    }
    auto const explicit_top = synthesize_with_embedded_yosys(input, std::string("top"));
    if(explicit_top.top != "top" || explicit_top.cells == 0 || explicit_top.netlist_json.empty()) { return 1; }
    if(explicit_top.netlist_json.find("\"modules\"") == std::string::npos || explicit_top.netlist_json.find("\"ports\"") == std::string::npos || explicit_top.netlist_json.find("\"cells\"") == std::string::npos) { return 2; }
    if(explicit_top.netlist_json.find("\"a\"") == std::string::npos || explicit_top.netlist_json.find("\"y\"") == std::string::npos || explicit_top.cell_types.empty()) { return 3; }
    auto const automatic_top = synthesize_with_embedded_yosys(input, std::nullopt);
    if(automatic_top.top != "top" || automatic_top.cells != explicit_top.cells) { return 4; }
    // Explicit names cannot inject a Yosys command through the synth pass.
    try
    {
        (void)synthesize_with_embedded_yosys(input, std::string("top; shell bad"));
        return 5;
    }
    catch(std::runtime_error const&) {}
    auto cost = [](embedded_yosys_result const& result)
    { return std::tuple(result.physical_models, result.estimated_wires, result.max_net_degree); };
    auto previous_cost = cost(explicit_top);
    for(std::uint8_t level = 2; level <= 4; ++level)
    {
        auto const result = synthesize_with_embedded_yosys(input, std::string("top"), level);
        if(result.top != "top" || result.netlist_json.empty() || result.cells == 0) { return 6; }
        if(cost(result) > previous_cost || result.selected_level < 1 || result.selected_level > level) { return 8; }
        if(result.selected_candidate.empty() || result.estimated_wires == 0 || result.max_net_degree == 0) { return 9; }
        previous_cost = cost(result);
    }
    try
    {
        (void)synthesize_with_embedded_yosys(input, std::string("top"), 0);
        return 7;
    }
    catch(std::runtime_error const&) {}
    auto const complementary=temporary.path/"complementary.v";
    {
        std::ofstream stream(complementary);
        stream<<"module complementary(input clk,input [7:0] d,output [31:0] y); reg [7:0] q; always @(posedge clk) q<=d; assign y={4{~q}}; endmodule\n";
    }
    auto const compact_register=synthesize_with_embedded_yosys(complementary,std::string("complementary"),1);
    if(compact_register.physical_models!=8 || compact_register.estimated_wires!=48 || compact_register.max_net_degree!=9)
    { throw std::runtime_error("complementary FF physical cost or merged output fanout estimate changed"); }
    auto const combinational = temporary.path / "combinational.v";
    {
        std::ofstream stream(combinational);
        stream << R"(module functions(input a,b,s,output [7:0] y);
assign y = {s?a:b, a^b, ~(a^b), a&~b, a|~b, a&b, ~(a&b), a|b};
endmodule
module arithmetic(input [3:0] a,b,output [4:0] unsigned_sum,
                  output signed [4:0] signed_sum,output [5:0] negative);
assign unsigned_sum = {1'b0,a} + {1'b0,b};
assign signed_sum = $signed(a) + $signed(b);
assign negative = -{2'b0,a};
endmodule
)";
    }
    for(std::uint8_t level = 1; level <= 4; ++level)
    {
        auto const functions = synthesize_with_embedded_yosys(combinational, std::string("functions"), level);
        auto const function_module = json::parse(functions.netlist_json).at("modules").at("functions");
        for(unsigned pattern{}; pattern < 8; ++pattern)
        {
            bool const a = (pattern & 1u) != 0, b = (pattern & 2u) != 0, s = (pattern & 4u) != 0;
            unsigned const expected = (unsigned(s ? a : b) << 7) | (unsigned(a != b) << 6) |
                                      (unsigned(a == b) << 5) | (unsigned(a && !b) << 4) |
                                      (unsigned(a || !b) << 3) | (unsigned(a && b) << 2) |
                                      (unsigned(!(a && b)) << 1) | unsigned(a || b);
            if(evaluate(function_module, {{"a",a},{"b",b},{"s",s}}).at("y") != expected)
            { throw std::runtime_error("mapped genlib truth table mismatch at profile " + std::to_string(level)); }
        }
        auto const arithmetic = synthesize_with_embedded_yosys(combinational, std::string("arithmetic"), level);
        auto const arithmetic_module = json::parse(arithmetic.netlist_json).at("modules").at("arithmetic");
        for(unsigned a{}; a < 16; ++a)
        {
            for(unsigned b{}; b < 16; ++b)
            {
                auto const output = evaluate(arithmetic_module, {{"a",a},{"b",b}});
                int const signed_a = a < 8 ? int(a) : int(a) - 16;
                int const signed_b = b < 8 ? int(b) : int(b) - 16;
                if(output.at("unsigned_sum") != a+b || output.at("signed_sum") != unsigned((signed_a+signed_b) & 31) ||
                   output.at("negative") != unsigned((-int(a)) & 63))
                { throw std::runtime_error("mapped full-adder arithmetic mismatch at profile " + std::to_string(level)); }
            }
        }
    }
}
