%% Standalone reference. No scheduler sleeps or assumptions about inter-sender order.
-module(actor_probe).
-export([run/0]).

words(0, _) -> [[]];
words(N, Alphabet) -> [[A|Rest] || A <- Alphabet, Rest <- words(N-1, Alphabet)].

take(0) -> receive {data, Tag, N} -> 10*Tag+N after 0 -> 0 end;
take(Tag) -> receive {data, Tag, N} -> 10*Tag+N after 0 -> 0 end.

mail(Tags, Selectors) ->
    [self() ! {data, T, N} || {T, N} <- lists:zip(Tags, lists:seq(1,length(Tags)))],
    Results = [take(T) || T <- Selectors ++ [0,0,0,0]],
    0 = take(0),
    Results.

%% Wait until DOWN is observable without consuming it.
queued(Ref) ->
    {messages, Messages} = process_info(self(), messages),
    case lists:keymember(Ref, 2, Messages) of
        true -> ok;
        false -> erlang:yield(), queued(Ref)
    end.

target() -> spawn_monitor(fun() -> receive stop -> ok end end).
take_down(R) -> receive {'DOWN',R,process,_,normal} -> 1 after 0 -> 0 end.
flag(true) -> 1;
flag(false) -> 0.

withdraw(When, Flush) ->
    {P, R} = target(),
    Opts = case Flush of true -> [info, flush]; false -> [info] end,
    case When of queued -> P ! stop, queued(R); active -> ok end,
    Info = erlang:demonitor(R, Opts),
    case When of
        active ->
            Fence = monitor(process, P),
            P ! stop,
            receive {'DOWN',Fence,process,P,normal} -> ok end;
        queued -> ok
    end,
    [flag(Info), take_down(R), take_down(R)].

order() ->
    Me = self(),
    {P, R} = spawn_monitor(fun() -> Me ! {data, 1, 7} end),
    First = receive
        {data, 1, N} -> 10+N;
        {'DOWN', R, process, P, _} -> error(early_down)
    end,
    Normal = receive {'DOWN', R, process, P, normal} -> 1 end,
    Missing = monitor(process, P),
    Absent = receive {'DOWN', Missing, process, P, noproc} -> 2 end,
    [First, Normal, Absent].

correlate() ->
    {A, R} = target(), {B, S} = target(),
    A ! stop, queued(R), B ! stop, queued(S),
    [take_down(S), take_down(R), take_down(S)].

emit(List) -> io:format("~s~n", [lists:join(" ", [integer_to_list(X) || X <- List])]).

run() ->
    io:format("OTP ~s ERTS ~s~n", [erlang:system_info(otp_release), erlang:system_info(version)]),
    [emit(mail(Tags, S)) || N <- lists:seq(0,4), Tags <- words(N,[1,2]), S <- words(3,[0,1,2])],
    [emit(withdraw(W,F)) || W <- [active,queued], F <- [false,true]],
    emit(order()),
    emit(correlate()).
