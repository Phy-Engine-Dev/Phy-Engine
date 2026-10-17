#include <phy_engine/phy_lab_wrapper/pe_to_pl.h>
#include <phy_engine/phy_lab_wrapper/pe_sim.h>
#include <phy_engine/model/models/digital/combinational/full_subtractor.h>
#include <phy_engine/model/models/digital/combinational/half_subtractor.h>
#include <array>
#include <iostream>
#include <stdexcept>
using logic=phy_engine::model::digital_node_statement_t;
void require(bool ok,char const* message){if(!ok)throw std::runtime_error(message);}
template<class Model,unsigned N> void primitive_four_states(){
 std::array<logic,4> states{logic::false_state,logic::true_state,logic::indeterminate_state,logic::high_impedence_state};
 for(unsigned selected=0;selected<3;++selected)for(unsigned word=0;word<(1u<<(2*N));++word){
  Model cell{};std::array<phy_engine::model::node_t,N+2> nodes{};for(auto& n:nodes)n.node_information.dn.state=logic::indeterminate_state;
  bool unknown=false;unsigned ones=0;std::array<unsigned,N> bits{};
  for(unsigned i=0;i<N;++i){auto state=states[(word>>(2*i))&3u];nodes[i].node_information.dn.state=state;cell.pins[i].nodes=&nodes[i];unknown|=state==logic::indeterminate_state||state==logic::high_impedence_state;bits[i]=state==logic::true_state;ones+=bits[i];}
  if(selected!=1)cell.pins[N].nodes=&nodes[N];if(selected!=0)cell.pins[N+1].nodes=&nodes[N+1];
  phy_engine::digital::digital_node_update_table table{};phy_engine::model::update_digital_clk_define(phy_engine::model::model_reserve_type_t<Model>{},cell,table,0,phy_engine::model::digital_update_method_t::update_table);
  auto difference=unknown?logic::indeterminate_state:(ones&1u)?logic::true_state:logic::false_state;
  unsigned borrowed=bits[1];if constexpr(N==3)borrowed+=bits[2];
  auto borrow=unknown?logic::indeterminate_state:borrowed>bits[0]?logic::true_state:logic::false_state;
  if(selected!=1)require(nodes[N].node_information.dn.state==difference,"optional subtractor difference changed four-state truth");
  if(selected!=0)require(nodes[N+1].node_information.dn.state==borrow,"optional subtractor borrow changed four-state truth");
 }
}
void sav_roundtrip(bool full){using namespace phy_engine::phy_lab_wrapper;unsigned n=full?3:2;
 for(unsigned selected=0;selected<3;++selected){
  phy_engine::netlist::netlist nl{};auto* sub=full?phy_engine::netlist::add_model(nl,phy_engine::model::FULL_SUB{}).mod:phy_engine::netlist::add_model(nl,phy_engine::model::HALF_SUB{}).mod;
  std::array<phy_engine::model::model_base*,3> input{};std::array<phy_engine::model::model_base*,2> output{};
  for(unsigned i=0;i<n;++i){input[i]=phy_engine::netlist::add_model(nl,phy_engine::model::INPUT{}).mod;auto& node=phy_engine::netlist::create_node(nl);require(phy_engine::netlist::add_to_node(nl,*input[i],0,node)&&phy_engine::netlist::add_to_node(nl,*sub,i,node),"connect subtractor input");}
  for(unsigned i=0;i<2;++i){if(selected!=2&&selected!=i)continue;output[i]=phy_engine::netlist::add_model(nl,phy_engine::model::OUTPUT{}).mod;auto& node=phy_engine::netlist::create_node(nl);require(phy_engine::netlist::add_to_node(nl,*output[i],0,node)&&phy_engine::netlist::add_to_node(nl,*sub,n+i,node),"connect subtractor output");}
  auto exported=pe_to_pl::convert(nl);require(exported.warnings.empty(),"physical subtractor unexpectedly warns");require(exported.ex.elements().size()==1+n+(selected==2?2:1),"subtractor did not export as one physical macro");
  auto ex=experiment::load_from_string(exported.ex.dump());auto c=pe::circuit::build_from(ex);c.set_analyze_type(PHY_ENGINE_ANALYZE_TR);c.set_tr(1e-9,1e-9);c.analyze();
  for(unsigned phase=0;phase<(1u<<n);++phase)for(unsigned pivot=0;pivot<n;++pivot)for(unsigned word=0;word<(1u<<n);++word){
    std::array<unsigned,3> value{};for(unsigned i=0;i<n;++i)value[i]=((word^phase)>>i)&1u;std::swap(value[0],value[pivot]);
    unsigned sum=0,borrowed=0;for(unsigned i=0;i<n;++i){sum+=value[i];if(i)borrowed+=value[i];ex.get_element(exported.element_by_pe_model.at(input[i])).data()["Properties"]["开关"]=value[i];}
    c.sync_inputs_from_pl(ex);c.digital_clk();
    if(output[0])require(c.logic_state(exported.element_by_pe_model.at(output[0]))==((sum&1u)?logic::true_state:logic::false_state),"SAV subtractor difference truth/pin mismatch");
    if(output[1])require(c.logic_state(exported.element_by_pe_model.at(output[1]))==((borrowed>value[0])?logic::true_state:logic::false_state),"SAV subtractor borrow truth/pin mismatch");
  }
 }
}
int main(){try{primitive_four_states<phy_engine::model::FULL_SUB,3>();primitive_four_states<phy_engine::model::HALF_SUB,2>();sav_roundtrip(false);sav_roundtrip(true);std::cout<<"Subtractor optional-output four-state truth and allphase/pivot binary SAV roundtrip PASS\n";}catch(std::exception const& e){std::cerr<<e.what()<<'\n';return 1;}}
