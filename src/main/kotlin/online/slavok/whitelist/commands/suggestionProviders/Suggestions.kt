package online.slavok.whitelist.commands.suggestionProviders

import com.mojang.brigadier.suggestion.SuggestionProvider
//? if >=1.22 {
/*import net.minecraft.commands.CommandSourceStack as ServerCommandSource
import net.minecraft.server.MinecraftServer*/
//?} else {
import net.minecraft.server.MinecraftServer
import net.minecraft.server.command.ServerCommandSource
//?}
//? if >=26.4 {
/*import net.minecraft.commands.suggestions.ServerOnlyCustomSuggestion*/
//?}
import online.slavok.whitelist.SimpleWhitelist

fun onlinePlayerSuggestions() = suggesting { server -> server.playerNames.asList() }

fun whitelistSuggestions() = suggesting { SimpleWhitelist.databaseManager.getAll() }

// 26.4 refuses arbitrary Brigadier suggestion providers and wants the game's own wrapper.
private fun suggesting(names: (MinecraftServer) -> List<String>): SuggestionProvider<ServerCommandSource> {
    //? if >=26.4 {
    /*return ServerOnlyCustomSuggestion { server, _, builder ->
        names(server).forEach { builder.suggest(it) }
        builder.buildFuture()
    }.toBrigadier()*/
    //?} else {
    return SuggestionProvider { context, builder ->
        names(context.source.server).forEach { builder.suggest(it) }
        builder.buildFuture()
    }
    //?}
}
